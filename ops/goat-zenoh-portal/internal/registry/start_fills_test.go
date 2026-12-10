package registry_test

// The data fixes a portal makes at start run only at the hub, and write a row
// only when its value is empty or wrong (design island-mode-multi-writer.md
// §5.2, schema version 7). Away from the hub they write nothing, so a routine
// restart there can never rewrite a row the hub has changed. A portal at one
// site (no site name) runs them as before.

import (
	"database/sql"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registry"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registrytest"
)

// legacyRows writes what the start fills repair: an unlabelled synthetic org,
// and a machine grant, a custody stamp and a leaf's custodian (an unexpired
// leaf on a free slot, which the quota counts as quarantined) keyed by a
// handle whose live slot gives it an anchor. It returns the anchor.
func legacyRows(t *testing.T, r *registry.Registry) string {
	t.Helper()
	ctx := t.Context()
	// The rows predate the installer's record: take it away while they are
	// written, and put it back after.
	var installed bool
	if err := r.DB().GetContext(ctx, &installed, `SELECT to_regclass('goat_installer.site') IS NOT NULL`); err != nil {
		t.Fatal(err)
	}
	if installed {
		var hub, epoch, site sql.NullString
		if err := r.DB().QueryRowContext(ctx, `SELECT (SELECT site FROM goat_installer.hub), (SELECT epoch FROM goat_installer.hub),
			(SELECT name FROM goat_installer.site)`).Scan(&hub, &epoch, &site); err != nil {
			t.Fatal(err)
		}
		if _, err := r.DB().ExecContext(ctx, `DELETE FROM goat_installer.hub; DELETE FROM goat_installer.site`); err != nil {
			t.Fatal(err)
		}
		defer func() {
			if _, err := r.DB().ExecContext(ctx, `INSERT INTO goat_installer.hub (site, epoch) SELECT $1, $2 WHERE $1::text IS NOT NULL`, hub, epoch); err != nil {
				t.Fatal(err)
			}
			registrytest.RecordSite(t, r.DB(), site.String)
		}()
	}
	if _, err := r.InitializeSlotPool(ctx, "start-fills-test", 4); err != nil {
		t.Fatal(err)
	}
	custodian, err := r.AllocateSlot(ctx, "erin-ops")
	if err != nil {
		t.Fatal(err)
	}
	machine, err := r.AllocateSlot(ctx, "erin-sensor-1")
	if err != nil {
		t.Fatal(err)
	}
	db := r.DB()
	for _, q := range []string{
		`INSERT INTO vendors (id, prefix, display_name, created_at, synthetic) VALUES (gen_random_uuid()::text, 'synthorg', 'Synth', 1, 1)`,
		`INSERT INTO machine_grants (custodian, quota, affiliation, site, granted_by, granted_at, updated_at)
		 VALUES ('erin-ops', 3, 'unit-alpha', '', 'operator', 1, 1)`,
	} {
		if _, err := db.ExecContext(ctx, q); err != nil {
			t.Fatalf("%s: %v", q, err)
		}
	}
	if _, err := db.ExecContext(ctx,
		`UPDATE slots SET enrolled_by = 'erin-ops', node_class = 'SENSOR', autonomy = 'manual',
		    affiliation = 'unit-alpha', enrolled_at = 1 WHERE slot_id = $1`, machine.SlotID); err != nil {
		t.Fatal(err)
	}
	if _, err := db.ExecContext(ctx,
		`INSERT INTO slot_leaves (slot_id, generation, serial, not_before, not_after, issued_for_custodian, issued_at)
		 SELECT slot_id, 1, 'ab', 1, $1, 'erin-ops', 1 FROM slots WHERE assigned_to IS NULL ORDER BY idx LIMIT 1`,
		registry.SlotLeafClock().Unix()+86400); err != nil {
		t.Fatal(err)
	}
	return custodian.SlotID
}

// leafCustodian is the custodian legacyRows' leaf names.
func leafCustodian(t *testing.T, r *registry.Registry) string {
	t.Helper()
	var c string
	if err := r.DB().GetContext(t.Context(), &c, `SELECT issued_for_custodian FROM slot_leaves WHERE issued_for_custodian <> ''`); err != nil {
		t.Fatal(err)
	}
	return c
}

func state(t *testing.T, r *registry.Registry) (fidelity, custodian string, stamps int) {
	t.Helper()
	ctx := t.Context()
	db := r.DB()
	if err := db.GetContext(ctx, &fidelity, `SELECT label_fidelity FROM vendors WHERE prefix = 'synthorg'`); err != nil {
		t.Fatal(err)
	}
	if err := db.GetContext(ctx, &custodian, `SELECT custodian FROM machine_grants`); err != nil {
		t.Fatal(err)
	}
	if err := db.GetContext(ctx, &stamps, `SELECT count(*) FROM slots WHERE enrolled_by = 'erin-ops'`); err != nil {
		t.Fatal(err)
	}
	return
}

func TestStartFillsDoNotRunAwayFromTheHub(t *testing.T) {
	r, _ := openWithHub(t, "site_a")
	ctx := t.Context()
	legacyRows(t, r)
	registrytest.RecordSite(t, r.DB(), "site_b")
	if err := r.SetSite(ctx, "site_b"); err != nil {
		t.Fatal(err)
	}
	n, err := r.RunStartFills(ctx)
	if err != nil {
		t.Fatal(err)
	}
	if n != (registry.StartFills{}) {
		t.Fatalf("start fills at site_b wrote %+v, want nothing", n)
	}
	fid, cust, stamps := state(t, r)
	if fid != "" || cust != "erin-ops" || stamps != 1 {
		t.Fatalf("rows changed at site_b: fidelity %q, custodian %q, handle stamps %d", fid, cust, stamps)
	}
	if c := leafCustodian(t, r); c != "erin-ops" {
		t.Fatalf("leaf custodian changed at site_b: %q", c)
	}
}

func TestStartFillsRunAtTheHubOnceOnly(t *testing.T) {
	r, _ := openWithHubEpoch(t, "site_a", testEpoch)
	ctx := t.Context()
	anchor := legacyRows(t, r)
	registrytest.RecordSite(t, r.DB(), "site_a")
	if err := r.SetSite(ctx, "site_a"); err != nil {
		t.Fatal(err)
	}
	if err := r.SetHub(ctx, "site_a"); err != nil {
		t.Fatal(err)
	}
	n, err := r.RunStartFills(ctx)
	if err != nil {
		t.Fatal(err)
	}
	if n.Labels != 1 || n.Grants != 1 || n.Stamps != 1 {
		t.Fatalf("start fills at the hub = %+v, want one label, one grant, one stamp", n)
	}
	fid, cust, stamps := state(t, r)
	if fid != "notional" || cust != anchor || stamps != 0 {
		t.Fatalf("after the hub's fills: fidelity %q, custodian %q (want %q), handle stamps %d", fid, cust, anchor, stamps)
	}
	if c := leafCustodian(t, r); c != anchor {
		t.Fatalf("leaf custodian after the hub's fills = %q, want the anchor %q", c, anchor)
	}
	// A second start writes nothing: every value is already right.
	if n, err := r.RunStartFills(ctx); err != nil || n != (registry.StartFills{}) {
		t.Fatalf("second start = %+v, %v; want nothing written", n, err)
	}
}

func TestOpenRunsNoStartFill(t *testing.T) {
	dsn := registrytest.DSN(t)
	r, err := registry.Open(dsn)
	if err != nil {
		t.Fatal(err)
	}
	legacyRows(t, r)
	if err := r.Close(); err != nil {
		t.Fatal(err)
	}
	r2, err := registry.Open(dsn)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = r2.Close() })
	if fid, cust, _ := state(t, r2); fid != "" || cust != "erin-ops" {
		t.Fatalf("Open rewrote rows: fidelity %q, custodian %q", fid, cust)
	}
}

// While the sites record different hubs, the hub makes no start fill either
// (portal_hub() is NULL until they agree).
func TestStartFillsWaitWhileTheSitesDisagreeOnTheHub(t *testing.T) {
	r, _ := openWithHub(t, "site_a")
	ctx := t.Context()
	legacyRows(t, r)
	registrytest.RecordSite(t, r.DB(), "site_a")
	if err := r.SetSite(ctx, "site_a"); err != nil {
		t.Fatal(err)
	}
	if err := r.SetHub(ctx, "site_a"); err != nil {
		t.Fatal(err)
	}
	putView(t, r, "site_b", "site_b")
	if n, err := r.RunStartFills(ctx); err != nil || n != (registry.StartFills{}) {
		t.Fatalf("start fills at site_a while site_b names itself the hub = %+v, %v; want nothing", n, err)
	}
	if fid, cust, _ := state(t, r); fid != "" || cust != "erin-ops" {
		t.Fatalf("rows changed: fidelity %q, custodian %q", fid, cust)
	}
	if c := leafCustodian(t, r); c != "erin-ops" {
		t.Fatalf("leaf custodian changed while the sites disagree: %q", c)
	}
}

// The custody stamps are part of a slot's enrolment record (schema version
// 10): the hub rekeys them as re-stamps, which need the hub epoch. Without one
// it rekeys the grants and leaves the stamps.
func TestStartFillsLeaveStampsWithoutAnEpoch(t *testing.T) {
	r, _ := openWithHub(t, "site_a")
	ctx := t.Context()
	anchor := legacyRows(t, r)
	registrytest.RecordSite(t, r.DB(), "site_a")
	if err := r.SetSite(ctx, "site_a"); err != nil {
		t.Fatal(err)
	}
	if err := r.SetHub(ctx, "site_a"); err != nil {
		t.Fatal(err)
	}
	n, err := r.RunStartFills(ctx)
	if err != nil {
		t.Fatal(err)
	}
	if n.Grants != 1 || n.Stamps != 0 {
		t.Fatalf("start fills at a hub with no epoch = %+v, want the grant rekeyed and no stamp", n)
	}
	// A leaf's custodian is not part of the enrolment record: it is rekeyed
	// with the grants.
	if c := leafCustodian(t, r); c != anchor {
		t.Fatalf("leaf custodian at a hub with no epoch = %q, want the anchor %q", c, anchor)
	}
}
