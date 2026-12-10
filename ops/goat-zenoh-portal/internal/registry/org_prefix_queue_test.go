package registry_test

// Class 4 for orgs (design island-mode-multi-writer.md §3.1: each secondary
// unique index becomes the primary key or is removed). vendors.prefix is not
// an index: a site refuses a second org under a prefix it holds, Spock's apply
// takes another site's org under it, and the prefix is then one entry of the
// resolution queue. What references an org references its id, so the hub's
// resolution, deleting the losing org by id, takes only that org's rows.

import (
	"errors"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registry"
)

// applied writes q as Spock's apply does: session_replication_role = replica,
// which fires no ordinary trigger and keeps foreign keys checked.
func applied(t *testing.T, r *registry.Registry, q string) {
	t.Helper()
	tx, err := r.DB().BeginTxx(t.Context(), nil)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = tx.Rollback() }()
	if _, err := tx.ExecContext(t.Context(), `SET LOCAL session_replication_role = replica`); err != nil {
		t.Fatal(err)
	}
	if _, err := tx.ExecContext(t.Context(), q); err != nil {
		t.Fatalf("%s: %v", q, err)
	}
	if err := tx.Commit(); err != nil {
		t.Fatal(err)
	}
}

func count(t *testing.T, r *registry.Registry, q string, args ...any) int {
	t.Helper()
	var n int
	if err := r.DB().GetContext(t.Context(), &n, q, args...); err != nil {
		t.Fatalf("%s: %v", q, err)
	}
	return n
}

func TestAnOrgFromAnotherSiteUnderAHeldPrefixIsAppliedAndQueued(t *testing.T) {
	r := open(t)
	ctx := t.Context()
	if err := r.CreateVendor(ctx, &registry.Vendor{Prefix: "okapi", DisplayName: "at a"}); err != nil {
		t.Fatal(err)
	}
	if err := r.CreateVendor(ctx, &registry.Vendor{Prefix: "okapi", DisplayName: "again at a"}); !errors.Is(err, registry.ErrVendorExists) {
		t.Fatalf("a second org under a prefix this site holds: %v, want ErrVendorExists", err)
	}
	if _, err := r.DB().ExecContext(ctx, `INSERT INTO vendors (prefix, display_name, created_at) VALUES ('okapi', 'by SQL', 1)`); err == nil {
		t.Fatal("a second org under a held prefix, written by SQL at this site, was accepted")
	}

	applied(t, r, `INSERT INTO vendors (id, prefix, display_name, approved_at, approver, created_at)
		VALUES ('org-made-at-b', 'okapi', 'at b', 1, 'b', 1)`)
	if n := count(t, r, `SELECT count(*) FROM vendors WHERE prefix = 'okapi'`); n != 2 {
		t.Fatalf("orgs under okapi after the other site's arrived = %d, want 2 (this site's and the other's)", n)
	}
	var got []string
	if err := r.DB().SelectContext(ctx, &got,
		`SELECT kind FROM value_collisions WHERE table_name = 'vendors' AND value = 'okapi'`); err != nil {
		t.Fatal(err)
	}
	if len(got) != 1 || got[0] != "collision" {
		t.Fatalf("queue for okapi = %v, want one collision", got)
	}

	// The hub's resolution: the losing org is deleted by id.
	if _, err := r.DB().ExecContext(ctx, `DELETE FROM vendors WHERE id = 'org-made-at-b'`); err != nil {
		t.Fatal(err)
	}
	if n := count(t, r, `SELECT count(*) FROM value_collisions WHERE table_name = 'vendors' AND value = 'okapi'`); n != 0 {
		t.Fatalf("queue entries for okapi after the losing org is deleted = %d, want 0", n)
	}
}

func TestWhatReferencesAnOrgReferencesItsID(t *testing.T) {
	r := open(t)
	ctx := t.Context()
	v := &registry.Vendor{Prefix: "quagga", DisplayName: "Quagga"}
	if err := r.CreateVendor(ctx, v); err != nil {
		t.Fatal(err)
	}
	topic, err := r.CreateTopic(ctx, &registry.Topic{VendorPrefix: "quagga", KeyPattern: "quagga/tracks-demo/entity/v1",
		Format: "protobuf:Entity", Description: "test"})
	if err != nil {
		t.Fatal(err)
	}
	if err := r.EnsureDefaultEnvelope(ctx, "quagga", "", registry.DefaultBaselines()); err != nil {
		t.Fatal(err)
	}
	if n := count(t, r, `SELECT count(*) FROM topics WHERE id = $1 AND vendor_id = $2`, topic, v.ID); n != 1 {
		t.Fatalf("the topic does not reference its org's id %s", v.ID)
	}
	if n := count(t, r, `SELECT count(*) FROM envelopes WHERE anchor = 'quagga' AND vendor_id = $1`, v.ID); n != 1 {
		t.Fatalf("the envelope does not reference its org's id %s", v.ID)
	}
	if _, err := r.CreateTopic(ctx, &registry.Topic{VendorPrefix: "nobody", KeyPattern: "nobody/tracks-demo/entity/v1",
		Format: "protobuf:Entity", Description: "test"}); err == nil {
		t.Fatal("a topic of an org that does not exist was accepted")
	}

	applied(t, r, `INSERT INTO vendors (id, prefix, display_name, created_at) VALUES ('org-made-at-b', 'quagga', 'at b', 1)`)
	if _, err := r.DB().ExecContext(ctx, `DELETE FROM vendors WHERE id = 'org-made-at-b'`); err != nil {
		t.Fatal(err)
	}
	if n := count(t, r, `SELECT count(*) FROM topics WHERE id = $1`, topic); n != 1 {
		t.Fatal("deleting the other org under the prefix took this org's topic")
	}
	if _, err := r.DB().ExecContext(ctx, `DELETE FROM vendors WHERE id = $1`, v.ID); err != nil {
		t.Fatal(err)
	}
	if n := count(t, r, `SELECT count(*) FROM topics WHERE id = $1`, topic); n != 0 {
		t.Fatal("deleting the org left its topic")
	}
}

// While two orgs hold one prefix (a queue entry the hub has not resolved), a
// statement that names an org by its prefix acts on neither: approve, delete,
// the bundle and every other change are refused with ErrOrgPrefixQueued, and
// a read by prefix names the queue instead of answering with either org.
func TestAQueuedPrefixActsOnNeitherOrg(t *testing.T) {
	r := open(t)
	ctx := t.Context()
	if err := r.CreateVendor(ctx, &registry.Vendor{Prefix: "zorilla", DisplayName: "at a"}); err != nil {
		t.Fatal(err)
	}
	applied(t, r, `INSERT INTO vendors (id, prefix, display_name, created_at) VALUES ('org-made-at-b', 'zorilla', 'at b', 1)`)
	refused := func(what string, err error) {
		t.Helper()
		if !errors.Is(err, registry.ErrOrgPrefixQueued) {
			t.Fatalf("%s on a queued prefix: %v, want ErrOrgPrefixQueued", what, err)
		}
	}
	refused("approve", r.ApproveVendor(ctx, "zorilla", "operator"))
	refused("delete", r.DeleteVendor(ctx, "zorilla"))
	refused("mark bundle", r.MarkBundle(ctx, "zorilla", "tok", "/nowhere/bundle.tgz"))
	_, _, err := r.LookupBundle(ctx, "zorilla", "tok")
	refused("bundle read", err)
	refused("bundle download", r.RecordBundleDownload(ctx, "zorilla"))
	refused("display name", r.UpdateVendorDisplayName(ctx, "zorilla", "renamed"))
	_, err = r.GetVendor(ctx, "zorilla")
	refused("read", err)
	if n := count(t, r, `SELECT count(*) FROM vendors WHERE prefix = 'zorilla' AND approved_at IS NULL
		AND display_name IN ('at a', 'at b') AND COALESCE(bundle_token, '') = ''`); n != 2 {
		t.Fatalf("orgs under the queued prefix left as they were = %d, want 2", n)
	}

	// Resolved (the hub deletes the losing org by id), the prefix names one org again.
	if _, err := r.DB().ExecContext(ctx, `DELETE FROM vendors WHERE id = 'org-made-at-b'`); err != nil {
		t.Fatal(err)
	}
	if err := r.ApproveVendor(ctx, "zorilla", "operator"); err != nil {
		t.Fatal(err)
	}
	if v, err := r.GetVendor(ctx, "zorilla"); err != nil || v.DisplayName != "at a" || v.ApprovedAt == nil {
		t.Fatalf("the resolved prefix's org = %+v, %v; want A's org, approved", v, err)
	}
	if err := r.ApproveVendor(ctx, "nobody-holds-this", "operator"); err != nil {
		t.Fatalf("approve of a prefix no org holds: %v, want no error as before", err)
	}
}

// The hub resolves a queued prefix by deleting the losing org by id. Arriving
// at another site through Spock's apply (no foreign-key cascade), that delete
// removes the losing org's topics, schemas and envelope, and leaves the other
// org's, which share the prefix.
func TestAnAppliedOrgDeleteTakesOnlyThatOrgsRows(t *testing.T) {
	r := open(t)
	ctx := t.Context()
	if err := r.CreateVendor(ctx, &registry.Vendor{Prefix: "quagga", DisplayName: "at a"}); err != nil {
		t.Fatal(err)
	}
	if _, err := r.DB().ExecContext(ctx, `INSERT INTO topics (vendor_prefix, key_pattern, format, created_at) VALUES ('quagga', 'quagga/kept', 'json', 1)`); err != nil {
		t.Fatal(err)
	}
	applied(t, r, `INSERT INTO vendors (id, prefix, display_name, created_at) VALUES ('org-made-at-b', 'quagga', 'at b', 1)`)
	applied(t, r, `INSERT INTO topics (id, vendor_prefix, vendor_id, key_pattern, format, created_at) VALUES (portal_derived_id('topic', 'quagga', 'quagga/lost'), 'quagga', 'org-made-at-b', 'quagga/lost', 'json', 1)`)

	applied(t, r, `DELETE FROM vendors WHERE id = 'org-made-at-b'`)
	if n := count(t, r, `SELECT count(*) FROM topics WHERE key_pattern = 'quagga/kept'`); n != 1 {
		t.Fatalf("the remaining org's topic after the other org's delete = %d rows, want 1", n)
	}
	if n := count(t, r, `SELECT count(*) FROM topics WHERE vendor_id = 'org-made-at-b'`); n != 0 {
		t.Fatalf("the deleted org's topics = %d rows, want 0", n)
	}
}
