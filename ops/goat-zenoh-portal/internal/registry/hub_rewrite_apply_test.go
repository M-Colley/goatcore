package registry_test

// The hub's own slot rewrites, as another site's apply receives them. Spock's
// apply is stood in for by a replica session whose sending node the test
// names: goat_installer.sending_node() is replaced by one that reads a session
// setting, so the guard's "from the hub" test runs on the same node name the
// installer would report.

import (
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registry"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registrytest"
)

// standInSender makes goat_installer.sending_node() return the session's
// goat_test.sender, and forwards_origins() false.
func standInSender(t *testing.T, r *registry.Registry) {
	t.Helper()
	if _, err := r.DB().ExecContext(t.Context(), `
		CREATE OR REPLACE FUNCTION goat_installer.sending_node() RETURNS text
		LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS
		$$ SELECT nullif(pg_catalog.current_setting('goat_test.sender', true), '') $$;
		CREATE OR REPLACE FUNCTION goat_installer.forwards_origins() RETURNS boolean
		LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$ SELECT false $$;`); err != nil {
		t.Fatal(err)
	}
}

// applyFrom runs stmts in one transaction as site's apply would: a replica
// session whose sending node is sender.
func applyFrom(t *testing.T, r *registry.Registry, sender string, stmts ...string) {
	t.Helper()
	ctx := t.Context()
	conn, err := r.DB().Conn(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = conn.Close() }()
	tx, err := conn.BeginTx(ctx, nil)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = tx.Rollback() }()
	for _, q := range append([]string{
		`SET LOCAL session_replication_role = replica`,
		`SELECT set_config('goat_test.sender', '` + sender + `', true)`,
	}, stmts...) {
		if _, err := tx.ExecContext(ctx, q); err != nil {
			t.Fatalf("%s: %v", q, err)
		}
	}
	if err := tx.Commit(); err != nil {
		t.Fatal(err)
	}
}

// hubOwnedEnrolledSlot claims and enrols a slot at the hub (site_a, range 0-1),
// then makes this database site_b. It returns the slot and its assignment.
func hubOwnedEnrolledSlot(t *testing.T, r *registry.Registry) (slot, assignment string) {
	t.Helper()
	ctx := t.Context()
	if _, err := r.InitializeSlotPool(ctx, "hub-rewrite-test", 4); err != nil {
		t.Fatal(err)
	}
	if err := r.SetSite(ctx, "site_a"); err != nil {
		t.Fatal(err)
	}
	if err := r.SetHub(ctx, "site_a"); err != nil {
		t.Fatal(err)
	}
	if err := r.ApplySlotRanges(ctx, mustRanges(t, "site_a:0-1,site_b:2-3"), "site_a", "site_a"); err != nil {
		t.Fatal(err)
	}
	if err := r.SetMachineGrant(ctx, "cust-hub", 5, "unit x", "", "operator"); err != nil {
		t.Fatal(err)
	}
	s, err := r.AllocateSlot(ctx, "sys-a")
	if err != nil || s.Idx > 1 {
		t.Fatalf("claim at site_a = %+v, %v", s, err)
	}
	if err := r.RecordMachineEnrollment(ctx, s.SlotID, "cust-hub", "SENSOR", "manual", "unit x", nil); err != nil {
		t.Fatal(err)
	}
	if err := r.DB().GetContext(ctx, &assignment, `SELECT assignment_id FROM slots WHERE slot_id = $1`, s.SlotID); err != nil {
		t.Fatal(err)
	}
	registrytest.RecordSite(t, r.DB(), "site_b")
	if err := r.SetSite(ctx, "site_b"); err != nil {
		t.Fatal(err)
	}
	standInSender(t, r)
	return s.SlotID, assignment
}

func refusals(t *testing.T, r *registry.Registry, slot string) []string {
	t.Helper()
	var reasons []string
	if err := r.DB().SelectContext(t.Context(), &reasons,
		`SELECT op || ':' || reason FROM portal_apply_refused WHERE key = $1 ORDER BY 1`, slot); err != nil {
		t.Fatal(err)
	}
	return reasons
}

// The hub's affiliation repair of a slot it owns (portal_restamp_affiliation:
// a re-stamp row, then the slot's record) is taken at another site whole.
func TestHubsAffiliationRepairOfItsOwnSlotIsTakenElsewhere(t *testing.T) {
	r, _ := openWithHubEpoch(t, "site_a", testEpoch)
	slot, assignment := hubOwnedEnrolledSlot(t, r)
	applyFrom(t, r, "site_a",
		`INSERT INTO portal_slot_restamps (id, slot_id, assignment_id, enrolled_by, node_class, autonomy, affiliation,
		   workloads, made_at, made_by, made_site, epoch)
		 VALUES ('rs-hub-1', '`+slot+`', '`+assignment+`', 'cust-hub', 'SENSOR', 'manual', 'unit-x', '', 1, 'repair', 'site_a', '`+testEpoch+`')`,
		`UPDATE slots SET affiliation = 'unit-x' WHERE slot_id = '`+slot+`'`)
	if got := slotColumn(t, r, slot, "affiliation"); got != "unit-x" {
		t.Errorf("affiliation at site_b = %q, want the hub's repaired spelling unit-x; refusals %v", got, refusals(t, r, slot))
	}
	if got := refusals(t, r, slot); len(got) != 0 {
		t.Errorf("the hub's repair was logged as refused at site_b: %v", got)
	}
}

// The hub's custodian-anchor stamp of a slot it owns (the boot migration's
// rewrite of enrolled_by from a handle to the anchor) is taken elsewhere.
func TestHubsAnchorStampOfItsOwnSlotIsTakenElsewhere(t *testing.T) {
	r, _ := openWithHubEpoch(t, "site_a", testEpoch)
	slot, assignment := hubOwnedEnrolledSlot(t, r)
	applyFrom(t, r, "site_a",
		`INSERT INTO portal_slot_restamps (id, slot_id, assignment_id, enrolled_by, node_class, autonomy, affiliation,
		   workloads, made_at, made_by, made_site, epoch)
		 VALUES ('rs-hub-2', '`+slot+`', '`+assignment+`', 'anchor-1', 'SENSOR', 'manual', 'unit x', '', 1, 'start-fills', 'site_a', '`+testEpoch+`')`,
		`UPDATE slots SET enrolled_by = 'anchor-1' WHERE slot_id = '`+slot+`'`)
	if got := enrolledBy(t, r, slot); got != "anchor-1" {
		t.Errorf("enrolled_by at site_b = %q, want the hub's anchor stamp anchor-1; refusals %v", got, refusals(t, r, slot))
	}
}

// Not loosened: the same record change from a site that neither owns the slot
// nor is the hub is still refused.
func TestARecordChangeFromAnotherSiteIsStillRefused(t *testing.T) {
	r, _ := openWithHubEpoch(t, "site_a", testEpoch)
	slot, _ := hubOwnedEnrolledSlot(t, r)
	applyFrom(t, r, "site_c", `UPDATE slots SET affiliation = 'unit-x' WHERE slot_id = '`+slot+`'`)
	if got := slotColumn(t, r, slot, "affiliation"); got != "unit x" {
		t.Errorf("affiliation at site_b = %q after site_c's change, want unit x kept", got)
	}
}

// Not loosened: an owner that is not the hub, changing the record of an
// assignment the hub has re-stamped, still loses to the hub's re-stamp where
// that re-stamp is held (version 25).
func TestAnOwnersEarlierChangeStillLosesToTheHubsRestamp(t *testing.T) {
	r, _ := openWithHubEpoch(t, "site_a", testEpoch)
	ctx := t.Context()
	s := ownedSlot(t, r) // claimed at site_b, range 2-3; this database is site_b
	if err := r.RecordMachineEnrollment(ctx, s.SlotID, "cust-owner", "SENSOR", "manual", "unit-x", nil); err != nil {
		t.Fatal(err)
	}
	registrytest.RecordSite(t, r.DB(), "site_a")
	if err := r.SetSite(ctx, "site_a"); err != nil {
		t.Fatal(err)
	}
	if _, err := r.DB().ExecContext(ctx, `SELECT portal_restamp_slot_at($1, 'cust-owner', 'SENSOR', 'manual', 'unit-hub', '', 'operator', 1)`, s.SlotID); err != nil {
		t.Fatal(err)
	}
	standInSender(t, r)
	applyFrom(t, r, "site_b", `UPDATE slots SET affiliation = 'unit-owner' WHERE slot_id = '`+s.SlotID+`'`)
	if got := slotColumn(t, r, s.SlotID, "affiliation"); got != "unit-hub" {
		t.Errorf("affiliation at the hub = %q, want its re-stamp unit-hub kept against the owner's earlier change", got)
	}
	if got := refusals(t, r, s.SlotID); len(got) != 1 || got[0] != "UPDATE:restamped" {
		t.Errorf("refusals = %v, want [UPDATE:restamped]", got)
	}
}
