package registry_test

// Schema version 27 (design island-mode-multi-writer.md §3.2): a bundle's
// download token is held only in portal_bundle_tokens, a local table, and in
// no row a replication set carries. The partition harness scenario
// portal-c2-bundle-token-site-local checks the other site's database.

import (
	"context"
	"errors"
	"slices"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/pgstore"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/pgtest"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registry"
)

// replicatedRowsHolding counts the rows of every replicated table whose text
// form holds s.
func replicatedRowsHolding(t *testing.T, r *registry.Registry, s string) map[string]int {
	t.Helper()
	out := map[string]int{}
	for _, tbl := range registry.ReplicatedTables {
		var n int
		if err := r.DB().GetContext(t.Context(), &n,
			`SELECT count(*) FROM `+tbl+` x WHERE strpos(row_to_json(x)::text, $1) > 0`, s); err != nil {
			t.Fatalf("%s: %v", tbl, err)
		}
		if n > 0 {
			out[tbl] = n
		}
	}
	return out
}

func localTokens(t *testing.T, r *registry.Registry, token string) int {
	t.Helper()
	var n int
	if err := r.DB().GetContext(t.Context(), &n,
		`SELECT count(*) FROM portal_bundle_tokens WHERE bundle_token = $1`, token); err != nil {
		t.Fatal(err)
	}
	return n
}

func TestBundleTokenTableIsLocal(t *testing.T) {
	if !slices.Contains(registry.LocalTables, "portal_bundle_tokens") {
		t.Fatal("portal_bundle_tokens is not in registry.LocalTables")
	}
	if slices.Contains(registry.ReplicatedTables, "portal_bundle_tokens") {
		t.Fatal("portal_bundle_tokens is in registry.ReplicatedTables")
	}
}

// An org's bundle token, from a mint and from a re-mint, is in the local
// table only, and the link still serves the bundle at this site.
func TestBundleToken_heldOnlyInTheLocalTable(t *testing.T) {
	r := open(t)
	ctx := context.Background()
	if err := r.CreateVendor(ctx, &registry.Vendor{Prefix: "tokco", APIKeyHash: "h"}); err != nil {
		t.Fatal(err)
	}
	for _, mint := range []struct{ token, path string }{
		{"tok-first-0001", "/tmp/tokco-1.tar.gz"},
		{"tok-second-0002", "/tmp/tokco-2.tar.gz"},
	} {
		if err := r.MarkBundle(ctx, "tokco", mint.token, mint.path); err != nil {
			t.Fatal(err)
		}
		if got := replicatedRowsHolding(t, r, mint.token); len(got) != 0 {
			t.Fatalf("replicated rows holding the token %s: %v, want none", mint.token, got)
		}
		if n := localTokens(t, r, mint.token); n != 1 {
			t.Fatalf("portal_bundle_tokens rows holding %s: %d, want 1", mint.token, n)
		}
		path, mintedAt, err := r.LookupBundle(ctx, "tokco", mint.token)
		if err != nil || path != mint.path || mintedAt == 0 {
			t.Fatalf("LookupBundle(%s) = %q, %d, %v; want %q, a mint time, nil", mint.token, path, mintedAt, err, mint.path)
		}
	}
	if _, _, err := r.LookupBundle(ctx, "tokco", "tok-first-0001"); !errors.Is(err, registry.ErrNotFound) {
		t.Fatalf("the replaced token: %v, want ErrNotFound", err)
	}
	if n := localTokens(t, r, "tok-first-0001"); n != 0 {
		t.Fatalf("the replaced token is still held (%d rows)", n)
	}
}

// A slot's cert stamps keep no token in the slot row.
func TestBundleToken_slotStampsHoldNoToken(t *testing.T) {
	r := open(t)
	ctx := context.Background()
	if _, err := r.InitializeSlotPool(ctx, "test-salt", 2); err != nil {
		t.Fatal(err)
	}
	s, err := r.AllocateSlot(ctx, "sys-tok")
	if err != nil {
		t.Fatal(err)
	}
	if err := r.StampSlotCert(ctx, s.SlotID, "/tmp/slot-tok-1.tar.gz"); err != nil {
		t.Fatal(err)
	}
	if err := r.StampSlotCertAt(ctx, s.SlotID, "/tmp/slot-tok-2.tar.gz", s.Generation, ""); err != nil {
		t.Fatal(err)
	}
	var row struct {
		Token  *string `db:"bundle_token"`
		Path   *string `db:"bundle_path"`
		Minted *int64  `db:"cert_minted_at"`
	}
	if err := r.DB().GetContext(ctx, &row,
		`SELECT bundle_token, bundle_path, cert_minted_at FROM slots WHERE slot_id = $1`, s.SlotID); err != nil {
		t.Fatal(err)
	}
	if row.Token != nil {
		t.Fatalf("slots.bundle_token = %q, want NULL", *row.Token)
	}
	if row.Path == nil || *row.Path != "/tmp/slot-tok-2.tar.gz" || row.Minted == nil {
		t.Fatalf("slot stamps = %v, %v; want the second bundle's path and a mint time", row.Path, row.Minted)
	}
}

// Deleting the org removes its token here.
func TestBundleToken_deleteVendorRemovesIt(t *testing.T) {
	r := open(t)
	ctx := context.Background()
	if err := r.CreateVendor(ctx, &registry.Vendor{Prefix: "goneco", APIKeyHash: "h"}); err != nil {
		t.Fatal(err)
	}
	if err := r.MarkBundle(ctx, "goneco", "tok-gone-0003", "/tmp/goneco.tar.gz"); err != nil {
		t.Fatal(err)
	}
	if err := r.DeleteVendor(ctx, "goneco"); err != nil {
		t.Fatal(err)
	}
	if n := localTokens(t, r, "tok-gone-0003"); n != 0 {
		t.Fatalf("a deleted org's token is still held (%d rows)", n)
	}
}

// Version 27 on a version 26 registry: the token an org row holds moves to
// the local table and still opens the link; no org or slot row keeps one.
func TestMigration27_movesHeldBundleTokens(t *testing.T) {
	ctx := context.Background()
	dsn := pgtest.DSN(t)
	db, err := pgstore.Open(ctx, dsn)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = db.Close() })
	at := slices.IndexFunc(registry.Migrations, func(m pgstore.Migration) bool { return m.Version == 27 })
	if at < 0 {
		t.Fatal("no migration version 27")
	}
	if err := pgstore.Migrate(ctx, db, registry.Migrations[:at]); err != nil {
		t.Fatal(err)
	}
	for _, q := range []string{
		`INSERT INTO vendors (prefix, display_name, created_at, bundle_token, bundle_path, bundle_minted_at)
		 VALUES ('heldco', 'heldco', 1, 'tok-held-0004', '/tmp/heldco.tar.gz', 2)`,
		`INSERT INTO vendors (prefix, display_name, created_at) VALUES ('noneco', 'noneco', 1)`,
		`INSERT INTO slots (slot_id, idx, cert_minted_at, bundle_token, bundle_path, bundle_minted_at)
		 VALUES ('slot-held', 0, 2, 'tok-held-0004', '/tmp/heldco.tar.gz', 2)`,
	} {
		if _, err := db.ExecContext(ctx, q); err != nil {
			t.Fatalf("%s: %v", q, err)
		}
	}
	r, err := registry.MigrateAndOpen(dsn)
	if err != nil {
		t.Fatalf("open (applies version 27): %v", err)
	}
	t.Cleanup(func() { _ = r.Close() })
	if got := replicatedRowsHolding(t, r, "tok-held-0004"); len(got) != 0 {
		t.Fatalf("replicated rows holding the token after version 27: %v, want none", got)
	}
	var n int
	if err := r.DB().GetContext(ctx, &n, `SELECT count(*) FROM portal_bundle_tokens`); err != nil || n != 1 {
		t.Fatalf("portal_bundle_tokens rows: %d, %v; want 1 (the org that held one)", n, err)
	}
	if path, _, err := r.LookupBundle(ctx, "heldco", "tok-held-0004"); err != nil || path != "/tmp/heldco.tar.gz" {
		t.Fatalf("LookupBundle after version 27 = %q, %v", path, err)
	}
}
