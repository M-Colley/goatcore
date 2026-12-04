package registry_test

// Every site records the hub it was given in portal_hub_views, a replicated
// table. A portal does not start when the site it names as hub records a
// different hub; while any two sites' hubs differ, no site changes a record
// with no owner. One database stands for the sites here, its site switched
// with SetSite; another site's row is written as Spock's apply writes it
// (session_replication_role = replica, which fires no ordinary trigger).

import (
	"errors"
	"testing"

	"github.com/jackc/pgx/v5/pgconn"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registry"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registrytest"
)

// putView writes site's row of portal_hub_views as a replicated row arrives.
func putView(t *testing.T, r *registry.Registry, site, hub string) {
	t.Helper()
	tx, err := r.DB().BeginTxx(t.Context(), nil)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = tx.Rollback() }()
	if _, err := tx.ExecContext(t.Context(), `SET LOCAL session_replication_role = replica`); err != nil {
		t.Fatal(err)
	}
	if _, err := tx.ExecContext(t.Context(),
		`INSERT INTO portal_hub_views (site, hub, set_at) VALUES ($1, $2, 1)
		 ON CONFLICT (site) DO UPDATE SET hub = EXCLUDED.hub`, site, hub); err != nil {
		t.Fatal(err)
	}
	if err := tx.Commit(); err != nil {
		t.Fatal(err)
	}
}

func TestAPortalWhoseHubRecordsAnotherHubDoesNotStart(t *testing.T) {
	r := open(t)
	ctx := t.Context()
	putView(t, r, "site_a", "site_c")
	registrytest.RecordSite(t, r.DB(), "site_b")
	if err := r.SetSite(ctx, "site_b"); err != nil {
		t.Fatal(err)
	}
	if err := r.SetHub(ctx, "site_a"); !errors.Is(err, registry.ErrHubDisagrees) {
		t.Fatalf("site_b given hub site_a, which records site_c: %v, want ErrHubDisagrees", err)
	}
	// The hub records itself: site_b starts.
	putView(t, r, "site_a", "site_a")
	if err := r.SetHub(ctx, "site_a"); err != nil {
		t.Fatalf("site_b given hub site_a, which records site_a: %v", err)
	}
	views, err := r.HubViews(ctx)
	if err != nil || views["site_b"] != "site_a" || views["site_a"] != "site_a" {
		t.Fatalf("hub views = %v, %v", views, err)
	}
}

// Two sites that each name themselves the hub would each own every record
// with no owner; while their rows differ, neither does.
func TestNoSiteOwnsAnOwnerlessRecordWhileTheHubsDiffer(t *testing.T) {
	r := open(t)
	ctx := t.Context()
	if _, err := r.InitializeSlotPool(ctx, "views", 3); err != nil {
		t.Fatal(err)
	}
	slot := registry.SlotAnchor("views", 2) // outside every range below: the hub's
	ranges, err := registry.ParseSlotRanges("site_a:0-0,site_b:1-1")
	if err != nil {
		t.Fatal(err)
	}
	if err := r.EnsureSlotRanges(ctx, ranges); err != nil {
		t.Fatal(err)
	}
	registrytest.RecordSite(t, r.DB(), "site_a")
	if err := r.SetSite(ctx, "site_a"); err != nil {
		t.Fatal(err)
	}
	if err := r.SetHub(ctx, "site_a"); err != nil {
		t.Fatal(err)
	}
	if err := r.RequireSlotOwner(ctx, slot); err != nil {
		t.Fatalf("the hub, every site agreeing: %v", err)
	}
	putView(t, r, "site_b", "site_b")
	if err := r.RequireSlotOwner(ctx, slot); !errors.Is(err, registry.ErrNotOwnerSite) {
		t.Fatalf("site_a while site_b names itself the hub: %v, want ErrNotOwnerSite", err)
	}
	putView(t, r, "site_b", "site_a")
	if err := r.RequireSlotOwner(ctx, slot); err != nil {
		t.Fatalf("the hub, once every site agrees again: %v", err)
	}
}

// A site writes only its own row.
func TestASiteWritesOnlyItsOwnHubView(t *testing.T) {
	r := open(t)
	ctx := t.Context()
	registrytest.RecordSite(t, r.DB(), "site_b")
	if err := r.SetSite(ctx, "site_b"); err != nil {
		t.Fatal(err)
	}
	_, err := r.DB().ExecContext(ctx,
		`INSERT INTO portal_hub_views (site, hub, set_at) VALUES ('site_a', 'site_b', 1)`)
	if !isPgCode(err, "GP001") {
		t.Fatalf("site_b writing site_a's hub view: %v, want GP001", err)
	}
}

func isPgCode(err error, code string) bool {
	var pgErr *pgconn.PgError
	return errors.As(err, &pgErr) && pgErr.Code == code
}

// Ranges written at two cut-off sites can overlap once both arrive (Spock's
// apply fires no ordinary trigger). A slot that two sites' ranges hold has no
// owner site: it is the hub's, neither site claims it, and a portal start
// whose list is not the one held is refused.
func TestASlotTwoRangesHoldIsTheHubs(t *testing.T) {
	r := open(t)
	ctx := t.Context()
	if _, err := r.InitializeSlotPool(ctx, "overlap", 4); err != nil {
		t.Fatal(err)
	}
	declared, err := registry.ParseSlotRanges("site_a:0-1,site_b:2-3")
	if err != nil {
		t.Fatal(err)
	}
	if err := r.EnsureSlotRanges(ctx, declared); err != nil {
		t.Fatal(err)
	}
	// site_b's own list, written while cut off, arrives: it overlaps site_a:0-1.
	tx, err := r.DB().BeginTxx(ctx, nil)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := tx.ExecContext(ctx, `SET LOCAL session_replication_role = replica`); err != nil {
		t.Fatal(err)
	}
	if _, err := tx.ExecContext(ctx, `INSERT INTO slot_ranges (site, lo, hi) VALUES ('site_b', 1, 1)`); err != nil {
		t.Fatal(err)
	}
	if err := tx.Commit(); err != nil {
		t.Fatal(err)
	}
	registrytest.RecordSite(t, r.DB(), "site_a")
	if err := r.SetSite(ctx, "site_a"); err != nil {
		t.Fatal(err)
	}
	if err := r.SetHub(ctx, "site_c"); err != nil {
		t.Fatal(err)
	}
	contested := registry.SlotAnchor("overlap", 1)
	if err := r.RequireSlotOwner(ctx, contested); !errors.Is(err, registry.ErrNotOwnerSite) {
		t.Fatalf("site_a on a slot site_b's range also holds: %v, want ErrNotOwnerSite (the hub's)", err)
	}
	for _, site := range []string{"site_a", "site_b"} {
		registrytest.RecordSite(t, r.DB(), site)
		if err := r.SetSite(ctx, site); err != nil {
			t.Fatal(err)
		}
		for i := 0; i < 2; i++ {
			s, err := r.AllocateSlot(ctx, site+"-claim")
			if err != nil {
				break
			}
			if s.Idx == 1 {
				t.Fatalf("%s claimed the contested slot", site)
			}
		}
	}
	registrytest.RecordSite(t, r.DB(), "site_c")
	if err := r.SetSite(ctx, "site_c"); err != nil {
		t.Fatal(err)
	}
	if err := r.RequireSlotOwner(ctx, contested); err != nil {
		t.Fatalf("the hub on the contested slot: %v", err)
	}
	if err := r.EnsureSlotRanges(ctx, declared); !errors.Is(err, registry.ErrSlotRangesChanged) {
		t.Fatalf("a start with the declared list while an overlap is held: %v, want ErrSlotRangesChanged", err)
	}
}

// A retired or severed site keeps its last row, naming another hub, and so
// leaves every record with no owner unwritable at every site. Only the hub
// removes it.
func TestTheHubForgetsARetiredSitesHubView(t *testing.T) {
	r := open(t)
	ctx := t.Context()
	if _, err := r.InitializeSlotPool(ctx, "retired", 3); err != nil {
		t.Fatal(err)
	}
	ranges, err := registry.ParseSlotRanges("site_a:0-0,site_b:1-1")
	if err != nil {
		t.Fatal(err)
	}
	if err := r.EnsureSlotRanges(ctx, ranges); err != nil {
		t.Fatal(err)
	}
	slot := registry.SlotAnchor("retired", 2) // outside every range: the hub's
	putView(t, r, "site_c", "site_c")         // site_c, once the hub, now retired
	registrytest.RecordSite(t, r.DB(), "site_b")
	if err := r.SetSite(ctx, "site_b"); err != nil {
		t.Fatal(err)
	}
	if err := r.SetHub(ctx, "site_a"); err != nil {
		t.Fatal(err)
	}
	if err := r.ForgetHubView(ctx, "site_c"); !errors.Is(err, registry.ErrNotOwnerSite) {
		t.Fatalf("site_b removing site_c's hub view: %v, want ErrNotOwnerSite", err)
	}
	registrytest.RecordSite(t, r.DB(), "site_a")
	if err := r.SetSite(ctx, "site_a"); err != nil {
		t.Fatal(err)
	}
	if err := r.SetHub(ctx, "site_a"); err != nil {
		t.Fatal(err)
	}
	if err := r.RequireSlotOwner(ctx, slot); !errors.Is(err, registry.ErrNotOwnerSite) {
		t.Fatalf("the hub while site_c's row names site_c: %v, want ErrNotOwnerSite", err)
	}
	if err := r.ForgetHubView(ctx, "site_c"); err != nil {
		t.Fatalf("the hub removing site_c's hub view: %v", err)
	}
	if err := r.RequireSlotOwner(ctx, slot); err != nil {
		t.Fatalf("the hub once site_c's row is gone: %v", err)
	}
	if err := r.ForgetHubView(ctx, "site_a"); !errors.Is(err, registry.ErrNotFound) {
		t.Fatalf("the hub removing its own row: %v, want ErrNotFound", err)
	}
}

// Once ranges written at two cut-off sites overlap, no declared list matches
// the stored rows and every start is refused. The hub removes the stray range,
// and the declared list starts again.
func TestTheHubRemovesAnOverlappingRange(t *testing.T) {
	r, _ := openWithHub(t, "site_c") // version 6: the server names the hub
	ctx := t.Context()
	declared, err := registry.ParseSlotRanges("site_a:0-1,site_b:2-3")
	if err != nil {
		t.Fatal(err)
	}
	if err := r.EnsureSlotRanges(ctx, declared); err != nil {
		t.Fatal(err)
	}
	tx, err := r.DB().BeginTxx(ctx, nil)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := tx.ExecContext(ctx, `SET LOCAL session_replication_role = replica`); err != nil {
		t.Fatal(err)
	}
	if _, err := tx.ExecContext(ctx, `INSERT INTO slot_ranges (site, lo, hi) VALUES ('site_b', 1, 1)`); err != nil {
		t.Fatal(err)
	}
	if err := tx.Commit(); err != nil {
		t.Fatal(err)
	}
	stray := registry.SlotRange{Site: "site_b", Lo: 1, Hi: 1}
	registrytest.RecordSite(t, r.DB(), "site_b")
	if err := r.SetSite(ctx, "site_b"); err != nil {
		t.Fatal(err)
	}
	if err := r.SetHub(ctx, "site_c"); err != nil {
		t.Fatal(err)
	}
	if err := r.RemoveSlotRange(ctx, stray); !errors.Is(err, registry.ErrNotOwnerSite) {
		t.Fatalf("site_b removing a range: %v, want ErrNotOwnerSite", err)
	}
	registrytest.RecordSite(t, r.DB(), "site_c")
	if err := r.SetSite(ctx, "site_c"); err != nil {
		t.Fatal(err)
	}
	if err := r.SetHub(ctx, "site_c"); err != nil {
		t.Fatal(err)
	}
	if err := r.EnsureSlotRanges(ctx, declared); !errors.Is(err, registry.ErrSlotRangesChanged) {
		t.Fatalf("a start while the overlap is held: %v, want ErrSlotRangesChanged", err)
	}
	if err := r.RemoveSlotRange(ctx, stray); err != nil {
		t.Fatalf("the hub removing the stray range: %v", err)
	}
	if err := r.EnsureSlotRanges(ctx, declared); err != nil {
		t.Fatalf("a start with the declared list once the stray range is gone: %v", err)
	}
	if err := r.RemoveSlotRange(ctx, stray); !errors.Is(err, registry.ErrNotFound) {
		t.Fatalf("removing it again: %v, want ErrNotFound", err)
	}
}

// While the sites record different hubs, no site removes a slot range, not
// even the one configured as the hub.
func TestNoSiteRemovesARangeWhileTheHubsDiffer(t *testing.T) {
	r, _ := openWithHub(t, "site_a") // version 6: the server names the hub
	ctx := t.Context()
	ranges, err := registry.ParseSlotRanges("site_a:0-1,site_b:2-3")
	if err != nil {
		t.Fatal(err)
	}
	if err := r.EnsureSlotRanges(ctx, ranges); err != nil {
		t.Fatal(err)
	}
	registrytest.RecordSite(t, r.DB(), "site_a")
	if err := r.SetSite(ctx, "site_a"); err != nil {
		t.Fatal(err)
	}
	if err := r.SetHub(ctx, "site_a"); err != nil {
		t.Fatal(err)
	}
	putView(t, r, "site_b", "site_b")
	if err := r.RemoveSlotRange(ctx, ranges[1]); !errors.Is(err, registry.ErrNotOwnerSite) {
		t.Fatalf("site_a removing a range while site_b names itself the hub: %v, want ErrNotOwnerSite", err)
	}
	putView(t, r, "site_b", "site_a")
	if err := r.RemoveSlotRange(ctx, ranges[1]); err != nil {
		t.Fatalf("the hub once every site agrees: %v", err)
	}
}
