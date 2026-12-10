package registry_test

import (
	"errors"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registry"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registrytest"
)

// A portal with a site name and no slot ranges does not start: every site
// would claim and collect from one pool while cut off.
func TestASiteNameNeedsSlotRanges(t *testing.T) {
	if err := registry.RequireRangesForSite("site_a", nil); err == nil {
		t.Fatal("site name with no slot ranges accepted")
	}
	ranges, err := registry.ParseSlotRanges("site_a:0-1")
	if err != nil {
		t.Fatal(err)
	}
	if err := registry.RequireRangesForSite("site_a", ranges); err != nil {
		t.Fatalf("site name with ranges: %v", err)
	}
	if err := registry.RequireRangesForSite("", nil); err != nil {
		t.Fatalf("single-site portal with no ranges: %v", err)
	}
}

// What no site owns belongs to the hub: a slot outside every range is
// collected and changed only at the hub, never at two cut-off sites.
func TestASlotOutsideEveryRangeBelongsToTheHub(t *testing.T) {
	r := open(t)
	ctx := t.Context()
	if _, err := r.InitializeSlotPool(ctx, "salt", 6); err != nil {
		t.Fatal(err)
	}
	// Five slots claimed while the portal ran at one site: idx 0 to 4.
	var last *registry.Slot
	for _, h := range []string{"s0", "s1", "s2", "s3", "s4"} {
		s, err := r.AllocateSlot(ctx, h)
		if err != nil {
			t.Fatal(err)
		}
		last = s
	}
	if last.Idx != 4 {
		t.Fatalf("fifth slot idx = %d, want 4", last.Idx)
	}
	ranges, err := registry.ParseSlotRanges("site_a:0-1,site_b:2-3")
	if err != nil {
		t.Fatal(err)
	}
	if err := r.EnsureSlotRanges(ctx, ranges); err != nil {
		t.Fatal(err)
	}
	if err := r.SetHub(ctx, "site_a"); err != nil {
		t.Fatal(err)
	}
	registrytest.RecordSite(t, r.DB(), "site_b")
	if err := r.SetSite(ctx, "site_b"); err != nil {
		t.Fatal(err)
	}
	if err := r.RequireSlotOwner(ctx, last.SlotID); !errors.Is(err, registry.ErrNotOwnerSite) {
		t.Fatalf("owner check of an out-of-range slot away from the hub: %v, want ErrNotOwnerSite", err)
	}
	if err := r.StampSlotCollectedAt(ctx, last.SlotID, last.Generation, ""); !errors.Is(err, registry.ErrNotOwnerSite) {
		t.Fatalf("collect an out-of-range slot away from the hub: %v, want ErrNotOwnerSite", err)
	}
	registrytest.RecordSite(t, r.DB(), "site_a")
	if err := r.SetSite(ctx, "site_a"); err != nil {
		t.Fatal(err)
	}
	if err := r.StampSlotCollectedAt(ctx, last.SlotID, last.Generation, ""); err != nil {
		t.Fatalf("collect an out-of-range slot at the hub: %v", err)
	}
}

// A request made before schema version 5 has no owner site; it is decided at
// the hub only, so two cut-off sites cannot decide it differently.
func TestARequestWithNoOwnerIsDecidedAtTheHub(t *testing.T) {
	r := open(t)
	ctx := t.Context()
	req := &registry.DataAccessRequest{RequesterID: "u1", Producer: "dingo", GranteeKind: "principal", GranteeID: "u1"}
	if err := r.CreateRequest(ctx, req); err != nil {
		t.Fatal(err)
	}
	if got, err := r.GetRequest(ctx, req.ID); err != nil || got.OwnerSite != "" {
		t.Fatalf("request made at one site = %+v, %v; want no owner site", got, err)
	}
	if err := r.SetHub(ctx, "site_a"); err != nil {
		t.Fatal(err)
	}
	registrytest.RecordSite(t, r.DB(), "site_b")
	if err := r.SetSite(ctx, "site_b"); err != nil {
		t.Fatal(err)
	}
	grant := &registry.Grant{GranteeKind: "principal", GranteeID: "u1", Producer: "dingo", GrantedBy: "custodian"}
	if err := r.ApproveRequest(ctx, req.ID, "custodian", "", grant); !errors.Is(err, registry.ErrNotOwnerSite) {
		t.Fatalf("approve an ownerless request away from the hub: %v, want ErrNotOwnerSite", err)
	}
	if err := r.DecideRequest(ctx, req.ID, registry.RequestDeclined, "custodian", "", ""); !errors.Is(err, registry.ErrNotOwnerSite) {
		t.Fatalf("decline an ownerless request away from the hub: %v, want ErrNotOwnerSite", err)
	}
	registrytest.RecordSite(t, r.DB(), "site_a")
	if err := r.SetSite(ctx, "site_a"); err != nil {
		t.Fatal(err)
	}
	if err := r.ApproveRequest(ctx, req.ID, "custodian", "", grant); err != nil {
		t.Fatalf("approve an ownerless request at the hub: %v", err)
	}
}

// Each slot has one owner: a start whose slot ranges differ from the ranges
// the registry holds is refused, and no overlapping range row is written.
func TestSlotRangesAreOneListWithoutOverlap(t *testing.T) {
	r := open(t)
	ctx := t.Context()
	first, err := registry.ParseSlotRanges("site_a:0-9,site_b:10-19")
	if err != nil {
		t.Fatal(err)
	}
	if err := r.EnsureSlotRanges(ctx, first); err != nil {
		t.Fatal(err)
	}
	// The same list in another order starts.
	same, _ := registry.ParseSlotRanges("site_b:10-19,site_a:0-9")
	if err := r.EnsureSlotRanges(ctx, same); err != nil {
		t.Fatalf("same ranges again: %v", err)
	}
	for _, decl := range []string{"site_a:0-4,site_b:5-19", "site_a:0-9,site_b:10-19,site_c:20-29", "site_a:0-9"} {
		other, err := registry.ParseSlotRanges(decl)
		if err != nil {
			t.Fatal(err)
		}
		if err := r.EnsureSlotRanges(ctx, other); !errors.Is(err, registry.ErrSlotRangesChanged) {
			t.Fatalf("start with %q over the held list: %v, want ErrSlotRangesChanged", decl, err)
		}
	}
	if _, err := r.DB().ExecContext(ctx, `INSERT INTO slot_ranges (site, lo, hi) VALUES ('site_c', 15, 25)`); err == nil {
		t.Fatal("an overlapping range row was written")
	}
	got, err := r.SlotRanges(ctx)
	if err != nil || len(got) != 2 {
		t.Fatalf("held ranges = %+v, %v; want the first two", got, err)
	}
}
