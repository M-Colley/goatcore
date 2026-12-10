package registry_test

// The slot pool is baked once, at the hub, and every other site receives it by
// replication (design island-mode-multi-writer.md §5.2, inventory row P36).
// A site that bakes its own copy while cut off collides with the hub's on
// heal, one conflict per slot.

import (
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registrytest"
)

func TestSlotPoolIsNotBakedAwayFromTheHub(t *testing.T) {
	r, _ := openWithHub(t, "site_a")
	ctx := t.Context()
	registrytest.RecordSite(t, r.DB(), "site_b")
	if err := r.SetSite(ctx, "site_b"); err != nil {
		t.Fatal(err)
	}
	n, err := r.InitializeSlotPool(ctx, "pool-hub-test", 4)
	if err != nil {
		t.Fatal(err)
	}
	var rows int
	if err := r.DB().GetContext(ctx, &rows, `SELECT count(*) FROM slots`); err != nil {
		t.Fatal(err)
	}
	if n != 0 || rows != 0 {
		t.Fatalf("site_b baked %d slots (%d rows); want none away from the hub", n, rows)
	}
}

func TestSlotPoolIsBakedAtTheHubOnce(t *testing.T) {
	r, _ := openWithHubEpoch(t, "site_a", testEpoch)
	ctx := t.Context()
	if err := r.SetSite(ctx, "site_a"); err != nil {
		t.Fatal(err)
	}
	if err := r.SetHub(ctx, "site_a"); err != nil {
		t.Fatal(err)
	}
	if n, err := r.InitializeSlotPool(ctx, "pool-hub-test", 4); err != nil || n != 4 {
		t.Fatalf("the hub baked %d slots, %v; want 4", n, err)
	}
	if n, err := r.InitializeSlotPool(ctx, "pool-hub-test", 4); err != nil || n != 0 {
		t.Fatalf("a second start baked %d slots, %v; want none", n, err)
	}
}
