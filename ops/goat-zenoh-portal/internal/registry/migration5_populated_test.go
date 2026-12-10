package registry_test

import (
	"context"
	"errors"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/pgstore"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/pgtest"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registry"
)

// Schema version 5 on a registry that already holds rows of every kind it
// reshapes: API keys move to key rows and still authenticate (a slot's key
// under the slot's assignment), revoked grants become ledger rows, decisions
// become decision rows, assigned slots get an assignment and keep their
// collection, and nothing is left on the org rows.
func TestMigration5_carriesAPopulatedV4Registry(t *testing.T) {
	ctx := context.Background()
	dsn := pgtest.DSN(t)
	db, err := pgstore.Open(ctx, dsn)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = db.Close() })
	if err := pgstore.Migrate(ctx, db, registry.Migrations[:4]); err != nil {
		t.Fatal(err)
	}
	if v, err := pgstore.SchemaVersion(ctx, db); err != nil || v != 4 {
		t.Fatalf("seeded at version %d, %v; want 4", v, err)
	}
	const t0, t1, t2 = int64(1700000000), int64(1700000100), int64(1700000200)
	slotA, slotB := registry.SlotAnchor("m", 0), registry.SlotAnchor("m", 1)
	for _, q := range []struct {
		sql  string
		args []any
	}{
		{`INSERT INTO vendors (prefix, api_key_hash, api_key_sha256, created_at) VALUES ('acme', 'h-acme', 'd-acme', $1)`, []any{t0}},
		{`INSERT INTO vendors (prefix, api_key_hash, api_key_sha256, created_at) VALUES ('oldco', 'h-old', '', $1)`, []any{t0}},
		{`INSERT INTO vendors (prefix, api_key_hash, api_key_sha256, created_at) VALUES ($1, 'h-slot', 'd-slot', $2)`, []any{slotA, t0}},
		{`INSERT INTO slots (slot_id, idx, assigned_to, assigned_at, identity_id, cert_minted_at, collected_at) VALUES ($1, 0, 'holder', $2, $3, $2, $4)`, []any{slotA, t0, idA, t1}},
		{`INSERT INTO slots (slot_id, idx) VALUES ($1, 1)`, []any{slotB}},
		{`INSERT INTO topics (vendor_prefix, key_pattern, format, created_at) VALUES ('acme', 'acme/x', 'json', $1)`, []any{t0}},
		{`INSERT INTO grants (id, grantee_kind, grantee_id, producer, granted_by, effective_from, created_at) VALUES ('grant-live', 'org', 'oldco', 'acme', 'custodian', $1, $1)`, []any{t0}},
		{`INSERT INTO grants (id, grantee_kind, grantee_id, producer, granted_by, effective_from, created_at, status, revoked_at, revoked_by) VALUES ('grant-gone', 'org', 'oldco', 'acme', 'custodian', $1, $1, 'revoked', $2, 'custodian-2')`, []any{t0, t1}},
		{`INSERT INTO data_access_requests (id, requester_id, producer, grantee_id, created_at) VALUES ('dar-p', 'u1', 'acme', 'u1', $1)`, []any{t0}},
		{`INSERT INTO data_access_requests (id, requester_id, producer, grantee_id, created_at, status, decided_by, decided_at, grant_id) VALUES ('dar-a', 'u2', 'acme', 'u2', $1, 'approved', 'custodian', $2, 'grant-live')`, []any{t0, t1}},
		{`INSERT INTO data_access_requests (id, requester_id, producer, grantee_id, created_at, status, decided_by, decided_at, note) VALUES ('dar-d', 'u3', 'acme', 'u3', $1, 'declined', 'custodian', $2, 'no')`, []any{t0, t2}},
	} {
		if _, err := db.ExecContext(ctx, q.sql, q.args...); err != nil {
			t.Fatalf("%s: %v", q.sql, err)
		}
	}

	r, err := registry.MigrateAndOpen(dsn)
	if err != nil {
		t.Fatalf("open (applies version 5 on the seeded rows): %v", err)
	}
	t.Cleanup(func() { _ = r.Close() })

	// Keys: moved to key rows, still authenticating, none left on org rows.
	for digest, prefix := range map[string]string{"d-acme": "acme", "d-slot": slotA} {
		if v, err := r.VendorByAPIKeySHA256(ctx, digest); err != nil || v.Prefix != prefix {
			t.Fatalf("key %s after version 5 = %+v, %v; want org %s", digest, v, err, prefix)
		}
	}
	if k, err := r.LegacyAPIKeyFor(ctx, "oldco"); err != nil || k.APIKeyHash != "h-old" {
		t.Fatalf("bcrypt-only key after version 5 = %+v, %v; want h-old", k, err)
	}
	var onOrgRows int
	if err := r.DB().GetContext(ctx, &onOrgRows, `SELECT count(*) FROM vendors WHERE api_key_hash <> '' OR api_key_sha256 <> ''`); err != nil || onOrgRows != 0 {
		t.Fatalf("org rows still holding a key: %d, %v", onOrgRows, err)
	}
	var stamped int
	if err := r.DB().GetContext(ctx, &stamped,
		`SELECT count(*) FROM vendor_api_keys k JOIN vendors v ON v.id = k.vendor_id JOIN slots s ON s.slot_id = v.prefix
		  WHERE k.assignment_id = s.assignment_id AND k.collect_round = s.collect_round`); err != nil || stamped != 1 {
		t.Fatalf("slot keys stamped with the slot's assignment and round: %d, %v; want 1", stamped, err)
	}

	// Grants: the revoked one is a ledger row, the active one is not.
	if g, err := r.GetGrant(ctx, "grant-gone"); err != nil || g.Status != registry.GrantRevoked || g.RevokedBy == nil || *g.RevokedBy != "custodian-2" {
		t.Fatalf("revoked grant after version 5 = %+v, %v", g, err)
	}
	if g, err := r.GetGrant(ctx, "grant-live"); err != nil || g.Status != registry.GrantActive {
		t.Fatalf("active grant after version 5 = %+v, %v", g, err)
	}

	// Requests: decisions are decision rows; a pending one stays pending and,
	// with no owner site, is decided at the hub.
	for id, want := range map[string]string{"dar-p": registry.RequestPending, "dar-a": registry.RequestApproved, "dar-d": registry.RequestDeclined} {
		q, err := r.GetRequest(ctx, id)
		if err != nil || q.Status != want || q.OwnerSite != "" {
			t.Fatalf("request %s after version 5 = %+v, %v; want %s with no owner site", id, q, err, want)
		}
	}
	if q, _ := r.GetRequest(ctx, "dar-a"); q.GrantID == nil || *q.GrantID != "grant-live" {
		t.Fatalf("approved request's grant after version 5 = %+v", q)
	}
	if err := r.DecideRequest(ctx, "dar-a", registry.RequestDeclined, "custodian", "", ""); !errors.Is(err, registry.ErrRequestNotPending) {
		t.Fatalf("second decision on a migrated decision: %v, want ErrRequestNotPending", err)
	}

	// Slots: the assigned one has an assignment and keeps its collection; the
	// free one has none.
	s, err := r.LiveSlotForAlias(ctx, "holder")
	if err != nil || s.AssignmentID == nil || *s.AssignmentID == "" || s.CollectedAt == nil || *s.CollectedAt != t1 {
		t.Fatalf("assigned slot after version 5 = %+v, %v; want an assignment and collected_at %d", s, err, t1)
	}
	var freeAssignment *string
	if err := r.DB().GetContext(ctx, &freeAssignment, `SELECT assignment_id FROM slots WHERE slot_id = $1`, slotB); err != nil || freeAssignment != nil {
		t.Fatalf("free slot's assignment = %v, %v; want none", freeAssignment, err)
	}
	var topics int
	if err := r.DB().GetContext(ctx, &topics, `SELECT count(*) FROM topics WHERE vendor_prefix = 'acme'`); err != nil || topics != 1 {
		t.Fatalf("topics after version 5 = %d, %v; want 1", topics, err)
	}
}
