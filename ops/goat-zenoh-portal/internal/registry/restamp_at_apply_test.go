package registry_test

// Schema version 25 (design island-mode-multi-writer.md §5.2, version 10's
// remote half): the parts that run outside Spock's apply. The apply itself is
// run by the partition harness (portal-c2-custody-restamp-by-hub,
// portal-c2-restamp-after-reallocation).

import (
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registry"
)

func slotXmin(t *testing.T, r *registry.Registry, idx int64) string {
	t.Helper()
	var x string
	if err := r.DB().GetContext(t.Context(), &x, `SELECT xmin::text FROM slots WHERE idx = $1`, idx); err != nil {
		t.Fatal(err)
	}
	return x
}

func slotIDAt(t *testing.T, r *registry.Registry, idx int64) string {
	t.Helper()
	var id string
	if err := r.DB().GetContext(t.Context(), &id, `SELECT slot_id FROM slots WHERE idx = $1`, idx); err != nil {
		t.Fatal(err)
	}
	return id
}

// The owner's re-assert writes again each queued slot this site owns, and
// only those, and empties the queue.
func TestOwnerReassertWritesTheQueuedSlotsThisSiteOwns(t *testing.T) {
	r, _ := openWithHubEpoch(t, "site_a", testEpoch)
	ctx := t.Context()
	ownedSlot(t, r) // ranges site_a:0-1, site_b:2-3; this database is now site_b
	owned, other := slotIDAt(t, r, 2), slotIDAt(t, r, 0)
	before := map[int64]string{2: slotXmin(t, r, 2), 0: slotXmin(t, r, 0)}
	for _, s := range []string{owned, other} {
		if _, err := r.DB().ExecContext(ctx, `INSERT INTO portal_slot_reassert_due (slot_id, restamp_id) VALUES ($1, 'r')`, s); err != nil {
			t.Fatal(err)
		}
	}
	var n int
	if err := r.DB().GetContext(ctx, &n, `SELECT portal_slot_reassert()`); err != nil {
		t.Fatal(err)
	}
	if n != 1 {
		t.Fatalf("portal_slot_reassert() = %d, want 1 (the slot site_b owns)", n)
	}
	if slotXmin(t, r, 2) == before[2] {
		t.Fatal("the slot site_b owns was not written again")
	}
	if slotXmin(t, r, 0) != before[0] {
		t.Fatal("a slot site_a owns was written by site_b's re-assert")
	}
	var left int
	if err := r.DB().GetContext(ctx, &left, `SELECT count(*) FROM portal_slot_reassert_due`); err != nil {
		t.Fatal(err)
	}
	if left != 0 {
		t.Fatalf("%d slots left queued, want 0", left)
	}
}

// A slot whose write a local guard refuses stays queued for the next run; the
// other queued slots are still written.
func TestOwnerReassertWritesTheOthersWhenOneSlotIsRefused(t *testing.T) {
	r, _ := openWithHubEpoch(t, "site_a", testEpoch)
	ctx := t.Context()
	ownedSlot(t, r) // site_b owns idx 2 and 3; this database is now site_b
	written, refused := slotIDAt(t, r, 2), slotIDAt(t, r, 3)
	before := slotXmin(t, r, 2)
	for _, s := range []string{refused, written} {
		if _, err := r.DB().ExecContext(ctx, `INSERT INTO portal_slot_reassert_due (slot_id, restamp_id) VALUES ($1, 'r')`, s); err != nil {
			t.Fatal(err)
		}
	}
	if _, err := r.DB().ExecContext(ctx, `CREATE FUNCTION test_refuse_slot() RETURNS trigger LANGUAGE plpgsql AS $$
		BEGIN IF NEW.slot_id = '`+refused+`' THEN RAISE EXCEPTION 'refused by a local guard'; END IF; RETURN NEW; END $$;
		CREATE TRIGGER test_refuse_slot BEFORE UPDATE ON slots FOR EACH ROW EXECUTE FUNCTION test_refuse_slot()`); err != nil {
		t.Fatal(err)
	}
	var n int
	if err := r.DB().GetContext(ctx, &n, `SELECT portal_slot_reassert()`); err != nil {
		t.Fatalf("one refused slot failed the whole re-assert: %v", err)
	}
	if n != 1 || slotXmin(t, r, 2) == before {
		t.Fatalf("portal_slot_reassert() = %d and the other slot written: %v, want 1 and true", n, slotXmin(t, r, 2) != before)
	}
	var left []string
	if err := r.DB().SelectContext(ctx, &left, `SELECT slot_id FROM portal_slot_reassert_due`); err != nil {
		t.Fatal(err)
	}
	if len(left) != 1 || left[0] != refused {
		t.Fatalf("queued after the run: %v, want only the refused slot %s", left, refused)
	}
}

// The re-assert is a site's own write: in a replica session it refuses.
func TestOwnerReassertRefusesInAReplicaSession(t *testing.T) {
	r, _ := openWithHubEpoch(t, "site_a", testEpoch)
	ctx := t.Context()
	conn, err := r.DB().Conn(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = conn.Close() }()
	if _, err := conn.ExecContext(ctx, `SET session_replication_role = replica`); err != nil {
		t.Fatal(err)
	}
	if _, err := conn.ExecContext(ctx, `SELECT portal_slot_reassert()`); err == nil {
		t.Fatal("portal_slot_reassert() ran in a replica session")
	}
}

// A refusal for a record the hub re-stamped is logged with its own reason.
func TestApplyRefusalTakesTheRestampedReason(t *testing.T) {
	r, _ := openWithHubEpoch(t, "site_a", testEpoch)
	if _, err := r.DB().ExecContext(t.Context(), `INSERT INTO portal_apply_refused (tbl, key, op, sender, reason, received)
		VALUES ('slots', 'k', 'UPDATE', 'site_b', 'restamped', '{}')`); err != nil {
		t.Fatalf("reason restamped refused: %v", err)
	}
}
