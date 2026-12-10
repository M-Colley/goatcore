package registry_test

// Slot ranges are written only at the hub (design island-mode-multi-writer.md
// §5.2, schema version 6): the hub writes them from its configuration; a
// portal at any other site writes none and refuses to start unless its own
// declared list is the one the hub wrote; the hub refuses a range that
// overlaps one it holds, and a restart that leaves a held range out. The hub
// is the one the installer records (installer/hub.sql), which the portal's
// GOAT_HUB_SITE must match. One database stands for both sites here, its site
// switched with SetSite, as the other multi-writer tests do.

import (
	"database/sql"
	"errors"
	"strings"
	"testing"
	"time"

	_ "github.com/jackc/pgx/v5/stdlib"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registry"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registrytest"
)

// openWithHub opens a fresh registry whose installer records hub ("" leaves
// no hub recorded), and returns its DSN too.
func openWithHub(t *testing.T, hub string) (*registry.Registry, string) {
	t.Helper()
	return openWithHubEpoch(t, hub, "")
}

// openWithHubEpoch is openWithHub that also records the hub epoch ("" leaves
// none). The installer records the hub as this site's name too.
func openWithHubEpoch(t *testing.T, hub, epoch string) (*registry.Registry, string) {
	t.Helper()
	dsn := registrytest.DSN(t)
	registrytest.InstallHub(t, dsn, hub, epoch, "")
	r, err := registry.Open(dsn)
	if err != nil {
		t.Fatalf("open: %v", err)
	}
	t.Cleanup(func() { _ = r.Close() })
	// The database starts as the hub's own: the installer records the hub as
	// this site, until a test moves it with RecordSite and SetSite.
	registrytest.RecordSite(t, r.DB(), hub)
	return r, dsn
}

func mustRanges(t *testing.T, s string) []registry.SlotRange {
	t.Helper()
	r, err := registry.ParseSlotRanges(s)
	if err != nil {
		t.Fatal(err)
	}
	return r
}

func TestRequireHubMatchesTheDatabase(t *testing.T) {
	r, _ := openWithHub(t, "site_a")
	ctx := t.Context()
	if err := r.RequireHub(ctx, "site_a"); err != nil {
		t.Fatalf("GOAT_HUB_SITE equal to the recorded hub: %v", err)
	}
	err := r.RequireHub(ctx, "site_c")
	if !errors.Is(err, registry.ErrHubMismatch) {
		t.Fatalf("GOAT_HUB_SITE site_c against recorded hub site_a: %v, want ErrHubMismatch", err)
	}
	if !strings.Contains(err.Error(), "site_a") || !strings.Contains(err.Error(), "site_c") {
		t.Fatalf("the error names neither hub: %v", err)
	}
	if err := r.RequireHub(ctx, ""); err != nil {
		t.Fatalf("a single-site portal needs no hub: %v", err)
	}
}

func TestRequireHubRefusesNoRecordedHub(t *testing.T) {
	r, _ := openWithHub(t, "")
	if err := r.RequireHub(t.Context(), "site_a"); !errors.Is(err, registry.ErrHubUnset) {
		t.Fatalf("no hub recorded: %v, want ErrHubUnset", err)
	}
}

func TestSlotRangesAreWrittenOnlyAtTheHub(t *testing.T) {
	r, dsn := openWithHub(t, "site_a")
	ctx := t.Context()
	cfg := mustRanges(t, "site_a:0-1,site_b:2-3")

	// A portal at site_b never inserts: before the hub's ranges have
	// arrived its declared list differs from what it holds, and it stops.
	registrytest.RecordSite(t, r.DB(), "site_b")
	if err := r.SetSite(ctx, "site_b"); err != nil {
		t.Fatal(err)
	}
	err := r.ApplySlotRanges(ctx, cfg, "site_b", "site_a")
	if !errors.Is(err, registry.ErrSlotRangesChanged) || !strings.Contains(err.Error(), "not reached this site") {
		t.Fatalf("site_b applying ranges the hub has not written: %v, want ErrSlotRangesChanged naming the wait", err)
	}
	if got, _ := r.SlotRanges(ctx); len(got) != 0 {
		t.Fatalf("site_b wrote ranges: %+v", got)
	}
	// Nor can it write them by claiming to be the hub: the database refuses.
	if err := r.ApplySlotRanges(ctx, cfg, "site_b", "site_b"); !errors.Is(err, registry.ErrNotOwnerSite) {
		t.Fatalf("site_b writing ranges as if it were the hub: %v, want ErrNotOwnerSite", err)
	}
	// Nor through EnsureSlotRanges, the single-site path.
	if err := r.EnsureSlotRanges(ctx, cfg); err == nil {
		t.Fatal("site_b wrote ranges through EnsureSlotRanges")
	}

	// The hub writes them, and the same list again is a no-op.
	registrytest.RecordSite(t, r.DB(), "site_a")
	if err := r.SetSite(ctx, "site_a"); err != nil {
		t.Fatal(err)
	}
	if err := r.ApplySlotRanges(ctx, cfg, "site_a", "site_a"); err != nil {
		t.Fatalf("the hub writing its ranges: %v", err)
	}
	if err := r.ApplySlotRanges(ctx, cfg, "site_a", "site_a"); err != nil {
		t.Fatalf("the hub writing the same ranges again: %v", err)
	}
	if got, _ := r.SlotRanges(ctx); len(got) != 2 {
		t.Fatalf("ranges after the hub wrote them: %+v", got)
	}

	// site_b now holds the hub's ranges: the same list starts; an empty or a
	// different one stops, naming both.
	registrytest.RecordSite(t, r.DB(), "site_b")
	if err := r.SetSite(ctx, "site_b"); err != nil {
		t.Fatal(err)
	}
	if err := r.ApplySlotRanges(ctx, cfg, "site_b", "site_a"); err != nil {
		t.Fatalf("site_b with the hub's ranges: %v", err)
	}
	if err := r.ApplySlotRanges(ctx, nil, "site_b", "site_a"); !errors.Is(err, registry.ErrSlotRangesChanged) {
		t.Fatalf("site_b with no ranges declared: %v, want ErrSlotRangesChanged", err)
	}
	err = r.ApplySlotRanges(ctx, mustRanges(t, "site_a:0-1,site_b:2-4"), "site_b", "site_a")
	if !errors.Is(err, registry.ErrSlotRangesChanged) {
		t.Fatalf("site_b declared differently: %v, want ErrSlotRangesChanged", err)
	}
	if !strings.Contains(err.Error(), "site_b:2-4") || !strings.Contains(err.Error(), "site_b:2-3") {
		t.Fatalf("the error does not name both lists: %v", err)
	}
	// A delete away from the hub is refused too.
	db := openDSN(t, dsn)
	if _, err := db.ExecContext(ctx, `DELETE FROM slot_ranges WHERE site = 'site_b'`); !isPgCode(err, "GP001") {
		t.Fatalf("site_b deleting a range: %v, want GP001", err)
	}
}

func TestTheHubRefusesAnOverlappingRange(t *testing.T) {
	r, _ := openWithHub(t, "site_a")
	ctx := t.Context()
	registrytest.RecordSite(t, r.DB(), "site_a")
	if err := r.SetSite(ctx, "site_a"); err != nil {
		t.Fatal(err)
	}
	if err := r.ApplySlotRanges(ctx, mustRanges(t, "site_a:0-1,site_b:2-3"), "site_a", "site_a"); err != nil {
		t.Fatal(err)
	}
	// site_c:3-5 overlaps site_b:2-3, which the hub already holds.
	// Built by hand: ParseSlotRanges already refuses an overlap inside one list.
	clash := append(mustRanges(t, "site_a:0-1,site_b:2-3"), registry.SlotRange{Site: "site_c", Lo: 3, Hi: 5})
	err := r.ApplySlotRanges(ctx, clash, "site_a", "site_a")
	if !errors.Is(err, registry.ErrSlotRangesOverlap) {
		t.Fatalf("an overlapping range at the hub: %v, want ErrSlotRangesOverlap", err)
	}
	// A range that overlaps none is added.
	if err := r.ApplySlotRanges(ctx, mustRanges(t, "site_a:0-1,site_b:2-3,site_c:4-5"), "site_a", "site_a"); err != nil {
		t.Fatalf("a new range at the hub: %v", err)
	}
	got, _ := r.SlotRanges(ctx)
	for _, g := range got {
		if g.Site == "site_c" && g.Lo != 4 {
			t.Fatalf("the overlapping range was written: %+v", got)
		}
	}
	if len(got) != 3 {
		t.Fatalf("ranges: %+v", got)
	}
}

// A restart of the hub never removes a range: a declared list that leaves a
// held range out is refused, naming it.
func TestTheHubKeepsEveryHeldRange(t *testing.T) {
	r, _ := openWithHub(t, "site_a")
	ctx := t.Context()
	registrytest.RecordSite(t, r.DB(), "site_a")
	if err := r.SetSite(ctx, "site_a"); err != nil {
		t.Fatal(err)
	}
	if err := r.ApplySlotRanges(ctx, mustRanges(t, "site_a:0-1,site_b:2-3"), "site_a", "site_a"); err != nil {
		t.Fatal(err)
	}
	err := r.ApplySlotRanges(ctx, mustRanges(t, "site_a:0-1"), "site_a", "site_a")
	if !errors.Is(err, registry.ErrSlotRangesChanged) || !strings.Contains(err.Error(), "site_b:2-3") {
		t.Fatalf("the hub leaving site_b:2-3 out: %v, want ErrSlotRangesChanged naming it", err)
	}
	if got, _ := r.SlotRanges(ctx); len(got) != 2 {
		t.Fatalf("ranges: %+v", got)
	}
}

func TestASingleSitePortalKeepsItsRanges(t *testing.T) {
	r, _ := openWithHub(t, "")
	ctx := t.Context()
	if err := r.ApplySlotRanges(ctx, mustRanges(t, "site_a:0-1"), "", ""); err != nil {
		t.Fatalf("a single-site portal writing its ranges: %v", err)
	}
	if got, _ := r.SlotRanges(ctx); len(got) != 1 {
		t.Fatalf("ranges: %+v", got)
	}
}

// Two overlapping ranges written at once, neither yet committed, are not both
// kept: the second waits for the first and is refused (version 5's trigger,
// which takes a transaction lock from version 6 on, so it sees the first row).
func TestTwoOverlappingRangesWrittenAtOnce(t *testing.T) {
	_, dsn := openWithHub(t, "")
	ctx := t.Context()
	db1, db2 := openDSN(t, dsn), openDSN(t, dsn)
	tx1, err := db1.BeginTx(ctx, nil)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = tx1.Rollback() }()
	if _, err := tx1.ExecContext(ctx, `INSERT INTO slot_ranges (site, lo, hi) VALUES ('site_a', 0, 5)`); err != nil {
		t.Fatal(err)
	}
	done := make(chan error, 1)
	go func() {
		_, err := db2.ExecContext(ctx, `INSERT INTO slot_ranges (site, lo, hi) VALUES ('site_b', 3, 8)`)
		done <- err
	}()
	select {
	case err := <-done:
		t.Fatalf("the second write did not wait for the first: %v", err)
	case <-time.After(300 * time.Millisecond):
	}
	if err := tx1.Commit(); err != nil {
		t.Fatal(err)
	}
	select {
	case err := <-done:
		if !isPgCode(err, "23514") {
			t.Fatalf("second overlapping range: %v, want check_violation 23514", err)
		}
	case <-time.After(10 * time.Second):
		t.Fatal("the second write never returned")
	}
}

func openDSN(t *testing.T, dsn string) *sql.DB {
	t.Helper()
	db, err := sql.Open("pgx", dsn)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = db.Close() })
	return db
}

// A site with a name claims only from a range stored for it. While no range
// is stored, before the hub declares any or while the hub replaces the list,
// it claims nothing; otherwise every running site would take any slot.
func TestANamedSiteClaimsNothingWhileNoRangeIsStored(t *testing.T) {
	r, dsn := openWithHub(t, "site_a")
	ctx := t.Context()
	if _, err := r.InitializeSlotPool(ctx, "salt", 6); err != nil {
		t.Fatal(err)
	}
	registrytest.RecordSite(t, r.DB(), "site_b")
	if err := r.SetSite(ctx, "site_b"); err != nil {
		t.Fatal(err)
	}
	if s, err := r.AllocateSlot(ctx, "before-ranges"); !errors.Is(err, registry.ErrSlotPoolExhausted) {
		t.Fatalf("site_b claimed with no range stored: slot %+v, err %v", s, err)
	}

	registrytest.RecordSite(t, r.DB(), "site_a")

	if err := r.SetSite(ctx, "site_a"); err != nil {
		t.Fatal(err)
	}
	if err := r.ApplySlotRanges(ctx, mustRanges(t, "site_a:0-1,site_b:2-3"), "site_a", "site_a"); err != nil {
		t.Fatal(err)
	}
	registrytest.RecordSite(t, r.DB(), "site_b")
	if err := r.SetSite(ctx, "site_b"); err != nil {
		t.Fatal(err)
	}
	s, err := r.AllocateSlot(ctx, "in-range")
	if err != nil || s.Idx != 2 {
		t.Fatalf("site_b claiming in its range: slot %+v, err %v, want idx 2", s, err)
	}

	// The hub removes the ranges to replace the list: until it writes the
	// new one, site_b claims nothing.
	registrytest.RecordSite(t, r.DB(), "site_a")
	if err := r.SetSite(ctx, "site_a"); err != nil {
		t.Fatal(err)
	}
	if _, err := openDSN(t, dsn).ExecContext(ctx, `DELETE FROM slot_ranges`); err != nil {
		t.Fatal(err)
	}
	registrytest.RecordSite(t, r.DB(), "site_b")
	if err := r.SetSite(ctx, "site_b"); err != nil {
		t.Fatal(err)
	}
	if s, err := r.AllocateSlot(ctx, "between-lists"); !errors.Is(err, registry.ErrSlotPoolExhausted) {
		t.Fatalf("site_b claimed while the hub replaced the ranges: slot %+v, err %v", s, err)
	}
}
