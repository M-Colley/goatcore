package api

import (
	"errors"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registry"
)

// An API key row whose org is gone authenticates no one (design
// island-mode-multi-writer.md §5.2, the org's offboarding). Another site can
// make a key for an org while cut off; when that row arrives after this site
// deleted the org, Spock's apply inserts it with no foreign-key check, and
// nothing removes it. Both legs of resolvePrincipal read the org row: the
// digest lookup selects from vendors (VendorByAPIKeySHA256) and the bcrypt leg
// joins it (LegacyAPIKeyFor), so the key finds no org and the token is refused.
func TestResolvePrincipal_KeyOfADeletedOrgIsRefused(t *testing.T) {
	s, reg := newAuthTestServer(t)
	ctx := t.Context()
	db := reg.DB()

	for _, tc := range []struct {
		name   string
		prefix string
		digest bool
		// unlearn removes the digest this site learnt for a bcrypt key at its
		// first use (vendor_api_key_digests, local, kept by DeleteVendor), so
		// the token reaches the bcrypt leg.
		unlearn bool
	}{
		{"digest key", "gone-digest", true, false},
		{"bcrypt key, digest learnt here", "gone-learnt", false, false},
		{"bcrypt key, no digest learnt", "gone-legacy", false, true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			key, err := generateAPIKey(tc.prefix)
			if err != nil {
				t.Fatal(err)
			}
			hash, digest, err := hashAPIKey(key)
			if err != nil {
				t.Fatal(err)
			}
			v := &registry.Vendor{Prefix: tc.prefix, DisplayName: tc.prefix, APIKeyHash: hash}
			if tc.digest {
				v.APIKeySHA256 = digest
			}
			if err := reg.CreateVendor(ctx, v); err != nil {
				t.Fatal(err)
			}
			if p, err := s.resolvePrincipal(ctx, key); err != nil || p == nil || p.Vendor != tc.prefix {
				t.Fatalf("the org's own key before its offboarding: %+v, %v; want the org", p, err)
			}

			// Offboard the org here, then let its key row arrive again as
			// Spock's apply would insert it: no foreign-key check.
			type keyRow struct {
				ID       string `db:"id"`
				VendorID string `db:"vendor_id"`
				Hash     string `db:"api_key_hash"`
				SHA256   string `db:"api_key_sha256"`
			}
			var k keyRow
			if err := db.GetContext(ctx, &k, `SELECT k.id, k.vendor_id, k.api_key_hash, k.api_key_sha256
			    FROM vendor_api_keys k JOIN vendors v ON v.id = k.vendor_id WHERE v.prefix = $1`, tc.prefix); err != nil {
				t.Fatal(err)
			}
			if err := reg.DeleteVendor(ctx, tc.prefix); err != nil {
				t.Fatal(err)
			}
			tx, err := db.BeginTxx(ctx, nil)
			if err != nil {
				t.Fatal(err)
			}
			defer func() { _ = tx.Rollback() }()
			if _, err := tx.ExecContext(ctx, `SET LOCAL session_replication_role = replica`); err != nil {
				t.Fatal(err)
			}
			if _, err := tx.ExecContext(ctx, `INSERT INTO vendor_api_keys (id, vendor_id, api_key_hash, api_key_sha256, created_at)
			    VALUES ($1, $2, $3, $4, 1)`, k.ID, k.VendorID, k.Hash, k.SHA256); err != nil {
				t.Fatal(err)
			}
			if err := tx.Commit(); err != nil {
				t.Fatal(err)
			}
			var n int
			if err := db.GetContext(ctx, &n, `SELECT count(*) FROM vendor_api_keys WHERE id = $1`, k.ID); err != nil || n != 1 {
				t.Fatalf("the arrived key row: %d rows, %v; want it present", n, err)
			}

			if tc.unlearn {
				if _, err := db.ExecContext(ctx, `DELETE FROM vendor_api_key_digests WHERE key_id = $1`, k.ID); err != nil {
					t.Fatal(err)
				}
				if legacy, err := reg.LegacyAPIKeyFor(ctx, tc.prefix); err != nil && !errors.Is(err, registry.ErrNotFound) {
					t.Fatal(err)
				} else if legacy != nil {
					t.Fatalf("bcrypt leg found key %s of a deleted org", legacy.ID)
				}
			}
			if p, err := s.resolvePrincipal(ctx, key); err != nil || p != nil {
				t.Fatalf("the key of a deleted org: %+v, %v; want no principal and no error", p, err)
			}
		})
	}
}
