package registry_test

// The store refuses a write for a slot whose stored owner is another site
// (gate row I6; design island-mode-write-inventory.md §3): a claim of a slot in
// another site's range (inventory row P1), a slot's identity (inventory row
// P14) and its lifecycle class (inventory row P16) change only at the slot's
// owner site, its enrolment record (inventory row P15) at the owner, by the
// hub's re-stamp or by an end of custody, and the grant half of a machine affiliation repair runs only at
// the hub (inventory row P13). The site is the stored row, a slot's owner the
// stored ranges, and the hub the installer's record: no session, database or
// role setting changes any of them. One database stands for both sites, its
// site switched with SetSite.

import (
	"context"
	"database/sql"
	"errors"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgconn"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registry"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registrytest"
)

// refusedHere reports whether err is the store's refusal at a site that does
// not own the record (SQLSTATE GP001, or the registry's ErrNotOwnerSite).
func refusedHere(err error) bool {
	if errors.Is(err, registry.ErrNotOwnerSite) {
		return true
	}
	var pgErr *pgconn.PgError
	return errors.As(err, &pgErr) && pgErr.Code == "GP001"
}

func atSite(t *testing.T, r *registry.Registry, site string) {
	t.Helper()
	registrytest.RecordSite(t, r.DB(), site)
	if err := r.SetSite(t.Context(), site); err != nil {
		t.Fatal(err)
	}
}

// claimSQL claims the slot at idx $1 the way allocateSlot does.
const claimSQL = `UPDATE slots SET assigned_to = $2, assigned_at = 1, revoked_at = NULL,
  assignment_id = gen_random_uuid()::text WHERE idx = $1`

func assignedTo(t *testing.T, r *registry.Registry, idx int64) string {
	t.Helper()
	var to sql.NullString
	if err := r.DB().GetContext(t.Context(), &to, `SELECT assigned_to FROM slots WHERE idx = $1`, idx); err != nil {
		t.Fatal(err)
	}
	return to.String
}

func slotColumn(t *testing.T, r *registry.Registry, slot, column string) string {
	t.Helper()
	var v sql.NullString
	if err := r.DB().GetContext(t.Context(), &v, `SELECT `+column+` FROM slots WHERE slot_id = $1`, slot); err != nil {
		t.Fatal(err)
	}
	return v.String
}

// Inventory row P1: a site claims only a slot in its own range.
func TestSlotClaimRefusedAtASiteThatDoesNotOwnTheRange(t *testing.T) {
	r, _ := openWithHubEpoch(t, "site_a", testEpoch)
	ctx := t.Context()
	ownedSlot(t, r) // ranges site_a:0-1, site_b:2-3; the registry is at site_b

	if _, err := r.DB().ExecContext(ctx, claimSQL, 0, "sys-b-takes-a"); !refusedHere(err) {
		t.Fatalf("site_b claims slot 0 of site_a's range: %v, want the owner-site refusal", err)
	}
	if got := assignedTo(t, r, 0); got != "" {
		t.Fatalf("slot 0 after the refused claim is assigned to %q", got)
	}
	if _, err := r.DB().ExecContext(ctx, claimSQL, 3, "sys-b-own"); err != nil {
		t.Fatalf("site_b claims slot 3 of its own range: %v", err)
	}
	atSite(t, r, "site_a")
	if _, err := r.DB().ExecContext(ctx, claimSQL, 0, "sys-a-own"); err != nil {
		t.Fatalf("site_a claims slot 0 of its own range: %v", err)
	}
	if _, err := r.DB().ExecContext(ctx, claimSQL, 3, "sys-a-takes-b"); !refusedHere(err) {
		t.Fatalf("site_a, the hub, claims slot 3 of site_b's range: %v, want the owner-site refusal", err)
	}
}

// Inventory row P14: a slot's identity changes only at the slot's owner site.
func TestSlotIdentityRefusedAtASiteThatDoesNotOwnTheSlot(t *testing.T) {
	r, _ := openWithHubEpoch(t, "site_a", testEpoch)
	ctx := t.Context()
	s := ownedSlot(t, r)
	before := slotColumn(t, r, s.SlotID, "identity_id")

	atSite(t, r, "site_a")
	if err := r.StampSlotIdentity(ctx, s.SlotID, "id-from-a"); !refusedHere(err) {
		t.Fatalf("StampSlotIdentity at site_a for site_b's slot: %v, want the owner-site refusal", err)
	}
	if _, err := r.DB().ExecContext(ctx, `UPDATE slots SET identity_id = 'id-from-a' WHERE slot_id = $1`, s.SlotID); !refusedHere(err) {
		t.Fatalf("a write of identity_id at site_a for site_b's slot: %v, want the owner-site refusal", err)
	}
	if got := slotColumn(t, r, s.SlotID, "identity_id"); got != before {
		t.Fatalf("identity_id after the refusals = %q, want %q", got, before)
	}
	atSite(t, r, "site_b")
	if err := r.StampSlotIdentity(ctx, s.SlotID, "id-from-b"); err != nil {
		t.Fatalf("StampSlotIdentity at site_b, the owner: %v", err)
	}
}

// Inventory row P16: a slot's lifecycle class changes only at the slot's
// owner site.
func TestSlotLifecycleRefusedAtASiteThatDoesNotOwnTheSlot(t *testing.T) {
	r, _ := openWithHubEpoch(t, "site_a", testEpoch)
	ctx := t.Context()
	s := ownedSlot(t, r)

	atSite(t, r, "site_a")
	if err := r.SetSlotLifecycleClass(ctx, s.SlotID, "test"); !errors.Is(err, registry.ErrNotOwnerSite) {
		t.Fatalf("SetSlotLifecycleClass at site_a for site_b's slot: %v, want ErrNotOwnerSite", err)
	}
	if got := slotColumn(t, r, s.SlotID, "lifecycle_class"); got != "" {
		t.Fatalf("lifecycle_class after the refusal = %q, want unset", got)
	}
	atSite(t, r, "site_b")
	if err := r.SetSlotLifecycleClass(ctx, s.SlotID, "test"); err != nil {
		t.Fatalf("SetSlotLifecycleClass at site_b, the owner: %v", err)
	}
	if got := slotColumn(t, r, s.SlotID, "lifecycle_class"); got != "test" {
		t.Fatalf("lifecycle_class at the owner = %q, want test", got)
	}
}

// A change that arrives from the owner through replication is taken: Spock's
// apply runs with session_replication_role = replica, where the store's
// ordinary triggers do not fire.
func TestSlotOwnerChangeArrivingByReplicationIsTaken(t *testing.T) {
	r, _ := openWithHubEpoch(t, "site_a", testEpoch)
	ctx := t.Context()
	s := ownedSlot(t, r)
	atSite(t, r, "site_a")

	conn, err := r.DB().Conn(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = conn.Close() }()
	if _, err := conn.ExecContext(ctx, `SET session_replication_role = replica`); err != nil {
		t.Fatal(err)
	}
	if _, err := conn.ExecContext(ctx, `UPDATE slots SET lifecycle_class = 'notional' WHERE slot_id = $1`, s.SlotID); err != nil {
		t.Fatalf("the owner's lifecycle change applied at site_a: %v", err)
	}
	if _, err := conn.ExecContext(ctx, claimSQL, 3, "sys-b-replicated"); err != nil {
		t.Fatalf("the owner's claim applied at site_a: %v", err)
	}
	if _, err := conn.ExecContext(ctx, `RESET session_replication_role`); err != nil {
		t.Fatal(err)
	}
	if got := slotColumn(t, r, s.SlotID, "lifecycle_class"); got != "notional" {
		t.Fatalf("lifecycle_class after the applied change = %q, want notional", got)
	}
}

// Inventory row P13: a machine affiliation repair runs only at the hub, its
// grant rows included.
func TestAffiliationRepairRefusedAwayFromTheHub(t *testing.T) {
	r, _ := openWithHubEpoch(t, "site_a", testEpoch)
	ctx := t.Context()
	ownedSlot(t, r) // the registry is at site_b; the grants were written at site_a
	if _, err := r.DB().ExecContext(ctx, `UPDATE machine_grants SET affiliation = 'Unit X' WHERE custodian = 'cust-two'`); err != nil {
		t.Fatal(err)
	}
	req := registry.AffiliationRepairRequest{From: []string{"Unit X"}, To: "unit-x", Reason: "Both spellings name one unit"}
	preview, err := r.RepairAffiliations(ctx, req, "", "")
	if err != nil {
		t.Fatalf("preview at site_b: %v", err)
	}
	req.Apply, req.ExpectedRevision = true, preview.Revision
	if _, err := r.RepairAffiliations(ctx, req, "operator", "operator"); !errors.Is(err, registry.ErrNotOwnerSite) {
		t.Fatalf("repair at site_b: %v, want ErrNotOwnerSite", err)
	}
	var aff string
	if err := r.DB().GetContext(ctx, &aff, `SELECT affiliation FROM machine_grants WHERE custodian = 'cust-two'`); err != nil {
		t.Fatal(err)
	}
	if aff != "Unit X" {
		t.Fatalf("grant affiliation after the refused repair = %q, want Unit X", aff)
	}
	atSite(t, r, "site_a")
	if _, err := r.RepairAffiliations(ctx, req, "operator", "operator"); err != nil {
		t.Fatalf("repair at site_a, the hub: %v", err)
	}
}

// No session, database or role setting moves the site or the hub the
// refusals read: each is set to name the owner and the hub, and each refusal
// still holds.
func TestSlotOwnerRefusalsTakeNoSetting(t *testing.T) {
	r, dsn := openWithHubEpoch(t, "site_a", testEpoch)
	ctx := t.Context()
	s := ownedSlot(t, r) // site_b owns s; the hub is site_a
	settings := map[string]string{
		"portal.site":            "site_b",
		"portal.enrolment_write": "on",
		"goat.hub_site":          "site_b",
		"goat.hub_epoch":         testEpoch,
		"portal.hub_site":        "site_b",
		"goat.site":              "site_b",
	}
	var dbname string
	if err := r.DB().GetContext(ctx, &dbname, `SELECT current_database()`); err != nil {
		t.Fatal(err)
	}

	// The writes the store refuses here: at site_a for site_b's slot, and at
	// site_b for the hub's repair of a grant.
	check := func(t *testing.T, how string, exec func(ctx context.Context, q string, args ...any) error) {
		t.Helper()
		atSite(t, r, "site_a")
		if err := exec(ctx, `UPDATE slots SET lifecycle_class = 'test' WHERE slot_id = $1`, s.SlotID); !refusedHere(err) {
			t.Errorf("%s: lifecycle at site_a for site_b's slot: %v, want the owner-site refusal", how, err)
		}
		if err := exec(ctx, `UPDATE slots SET identity_id = 'id-x' WHERE slot_id = $1`, s.SlotID); !refusedHere(err) {
			t.Errorf("%s: identity at site_a for site_b's slot: %v, want the owner-site refusal", how, err)
		}
		if err := exec(ctx, claimSQL, 3, "sys-a-takes-b"); !refusedHere(err) {
			t.Errorf("%s: claim at site_a of site_b's slot 3: %v, want the owner-site refusal", how, err)
		}
		atSite(t, r, "site_b")
		if err := exec(ctx, `SELECT portal_repair_grant_affiliation('cust-two', 'unit-x', 'unit-y')`); !refusedHere(err) {
			t.Errorf("%s: grant affiliation repair at site_b: %v, want the hub-only refusal", how, err)
		}
		// site_c owns no slot and is not the hub.
		atSite(t, r, "site_c")
		if err := exec(ctx, `UPDATE slots SET node_class = 'rogue', affiliation = 'rogue' WHERE slot_id = $1`, s.SlotID); !refusedHere(err) {
			t.Errorf("%s: enrolment record at site_c for site_b's slot: %v, want the refusal of a write outside the writer functions", how, err)
		}
	}

	t.Run("session SET", func(t *testing.T) {
		conn, err := r.DB().Conn(ctx)
		if err != nil {
			t.Fatal(err)
		}
		defer func() { _ = conn.Close() }()
		for k, v := range settings {
			if _, err := conn.ExecContext(ctx, `SELECT set_config($1, $2, false)`, k, v); err != nil {
				t.Fatal(err)
			}
		}
		check(t, "SET", func(ctx context.Context, q string, args ...any) error {
			_, err := conn.ExecContext(ctx, q, args...)
			return err
		})
	})

	for _, scope := range []string{"DATABASE", "ROLE"} {
		t.Run("ALTER "+scope+" SET", func(t *testing.T) {
			target := `DATABASE "` + dbname + `"`
			if scope == "ROLE" {
				target = `ROLE CURRENT_USER IN DATABASE "` + dbname + `"`
			}
			for k, v := range settings {
				if _, err := r.DB().ExecContext(ctx, `ALTER `+target+` SET "`+k+`" = '`+v+`'`); err != nil {
					t.Fatal(err)
				}
			}
			t.Cleanup(func() {
				_, _ = r.DB().ExecContext(context.WithoutCancel(ctx), `ALTER `+target+` RESET ALL`)
			})
			// A new session reads the defaults just set.
			fresh, err := sql.Open("pgx", dsn)
			if err != nil {
				t.Fatal(err)
			}
			defer func() { _ = fresh.Close() }()
			var got string
			if err := fresh.QueryRowContext(ctx, `SELECT current_setting('goat.hub_site', true)`).Scan(&got); err != nil || got != "site_b" {
				t.Fatalf("the new session does not see the %s setting: %q, %v", scope, got, err)
			}
			check(t, "ALTER "+scope, func(ctx context.Context, q string, args ...any) error {
				_, err := fresh.ExecContext(ctx, q, args...)
				return err
			})
		})
	}
}

// The refusals hold whatever route the write takes: a change of
// assignment_id, idx, assigned_to or revoked_at, an INSERT or a DELETE, a
// hub this site names for itself, an emptied site row, and a search_path
// that puts another portal_site() first.
func TestSlotOwnerRefusalsHoldOnEveryRoute(t *testing.T) {
	type step struct {
		name string
		sql  string
		args []any
	}
	cases := []struct {
		name  string
		setup []step // run first, at site_b unless the step says otherwise; must succeed
		atA   []step // run at site_a; each must be refused
	}{
		{name: "assignment_id cleared with an identity and a lifecycle class",
			atA: []step{{"clear", `UPDATE slots SET assignment_id = NULL, identity_id = 'id-x', lifecycle_class = 'test' WHERE idx = 2`, nil}}},
		{name: "assignment_id cleared alone",
			atA: []step{{"clear", `UPDATE slots SET assignment_id = NULL WHERE idx = 2`, nil}}},
		{name: "idx moved into this site's range",
			atA: []step{{"move", `UPDATE slots SET idx = 0 WHERE idx = 2`, nil}}},
		{name: "a free slot claimed with no new assignment_id",
			atA: []step{{"claim", `UPDATE slots SET assigned_to = 'sys-a', assigned_at = 1, revoked_at = NULL WHERE idx = 3`, nil}}},
		{name: "a revoked slot claimed again with its old assignment_id",
			setup: []step{{"revoke", `UPDATE slots SET assigned_to = NULL, revoked_at = 5 WHERE idx = 2`, nil}},
			atA:   []step{{"claim", `UPDATE slots SET assigned_to = 'sys-a', assigned_at = 6, revoked_at = NULL WHERE idx = 2`, nil}}},
		{name: "an assigned row inserted in another site's range",
			atA: []step{{"insert", `INSERT INTO slots (slot_id, idx, assigned_to, assignment_id, identity_id, lifecycle_class) VALUES ('rogue', 3, 'x', 'y', 'z', 'test')`, nil}}},
		{name: "another site's slot deleted",
			atA: []step{{"delete", `DELETE FROM slots WHERE idx = 2`, nil}}},
		{name: "a free slot given a holder with revoked_at set",
			atA: []step{{"claim", `UPDATE slots SET assigned_to = 'sys-a', assigned_at = 1, revoked_at = 7 WHERE idx = 3`, nil}}},
		{name: "a second row at another slot's index",
			atA: []step{{"insert", `INSERT INTO slots (slot_id, idx) VALUES ('dup-2', 2)`, nil}}},
		{name: "another site's slot given a new anchor",
			atA: []step{{"live", `UPDATE slots SET slot_id = 'rogue-anchor-2' WHERE idx = 2`, nil}, {"free", `UPDATE slots SET slot_id = 'rogue-anchor-3' WHERE idx = 3`, nil}}},
		{name: "every slot truncated",
			atA: []step{{"truncate", `TRUNCATE slots CASCADE`, nil}}},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			r, _ := openWithHubEpoch(t, "site_a", testEpoch)
			ctx := t.Context()
			ownedSlot(t, r) // site_b owns idx 2 and 3; the registry is at site_b
			for _, s := range c.setup {
				if _, err := r.DB().ExecContext(ctx, s.sql, s.args...); err != nil {
					t.Fatalf("setup %s at site_b: %v", s.name, err)
				}
			}
			atSite(t, r, "site_a")
			for _, s := range c.atA {
				if _, err := r.DB().ExecContext(ctx, s.sql, s.args...); !refusedHere(err) {
					t.Fatalf("%s at site_a: %v, want the owner-site refusal", s.name, err)
				}
			}
		})
	}

	t.Run("an unassigned row inserted anywhere", func(t *testing.T) {
		r, _ := openWithHubEpoch(t, "site_a", testEpoch)
		ownedSlot(t, r)
		if _, err := r.DB().ExecContext(t.Context(), `INSERT INTO slots (slot_id, idx) VALUES ('pool-9', 9)`); err != nil {
			t.Fatalf("an unassigned slot row at site_b: %v", err)
		}
	})

	t.Run("a slot in no range: the installer's hub, not one a site names", func(t *testing.T) {
		r, _ := openWithHubEpoch(t, "site_a", testEpoch)
		ctx := t.Context()
		ownedSlot(t, r) // at site_b
		db := r.DB()
		if _, err := db.ExecContext(ctx, `INSERT INTO slots (slot_id, idx) VALUES ('norange', 9)`); err != nil {
			t.Fatal(err)
		}
		for _, q := range []string{
			`UPDATE portal_site SET hub = 'site_b'`,
			`UPDATE portal_hub_views SET hub = 'site_b' WHERE site = 'site_b'`,
			`DELETE FROM portal_hub_views WHERE site <> 'site_b'`,
		} {
			_, _ = db.ExecContext(ctx, q) // whatever the views take, the installer still names site_a
		}
		if _, err := db.ExecContext(ctx, `UPDATE slots SET lifecycle_class = 'test', identity_id = 'x' WHERE slot_id = 'norange'`); !refusedHere(err) {
			t.Fatalf("site_b writes the hub's slot in no range after naming itself hub: %v, want the owner-site refusal", err)
		}
	})

	t.Run("slot ranges truncated away from the hub", func(t *testing.T) {
		r, _ := openWithHubEpoch(t, "site_a", testEpoch)
		ownedSlot(t, r) // at site_b
		if _, err := r.DB().ExecContext(t.Context(), `TRUNCATE slot_ranges`); !refusedHere(err) {
			t.Fatalf("TRUNCATE slot_ranges at site_b: %v, want the hub-only refusal", err)
		}
	})

	t.Run("a second row at the owner's own index", func(t *testing.T) {
		r, _ := openWithHubEpoch(t, "site_a", testEpoch)
		ownedSlot(t, r) // at site_b, which owns idx 2
		if _, err := r.DB().ExecContext(t.Context(), `INSERT INTO slots (slot_id, idx) VALUES ('dup-own-2', 2)`); !refusedHere(err) {
			t.Fatalf("site_b inserts a second slot row at its own index 2: %v, want the store's refusal", err)
		}
	})

	t.Run("two rows at one new index, inserted at once", func(t *testing.T) {
		r, _ := openWithHubEpoch(t, "site_a", testEpoch)
		ctx := t.Context()
		ownedSlot(t, r) // at site_b
		first, err := r.DB().BeginTx(ctx, nil)
		if err != nil {
			t.Fatal(err)
		}
		defer func() { _ = first.Rollback() }()
		if _, err := first.ExecContext(ctx, `INSERT INTO slots (slot_id, idx) VALUES ('race-a', 9)`); err != nil {
			t.Fatal(err)
		}
		done := make(chan error, 1)
		go func() {
			second, err := r.DB().BeginTx(ctx, nil)
			if err != nil {
				done <- err
				return
			}
			defer func() { _ = second.Rollback() }()
			if _, err := second.ExecContext(ctx, `INSERT INTO slots (slot_id, idx) VALUES ('race-b', 9)`); err != nil {
				done <- err
				return
			}
			done <- second.Commit()
		}()
		// The second insert is waiting on the first's lock before the first commits.
		deadline := time.Now().Add(10 * time.Second)
		for {
			select {
			case err := <-done:
				t.Fatalf("the second insert finished while the first was open: %v", err)
			default:
			}
			var waiting int
			if err := r.DB().GetContext(ctx, &waiting, `SELECT count(*) FROM pg_stat_activity
				WHERE datname = current_database() AND wait_event_type = 'Lock' AND query LIKE '%race-b%'`); err != nil {
				t.Fatal(err)
			}
			if waiting == 1 {
				break
			}
			if time.Now().After(deadline) {
				t.Fatal("the second insert never waited on the first")
			}
			time.Sleep(20 * time.Millisecond)
		}
		if err := first.Commit(); err != nil {
			t.Fatal(err)
		}
		if err := <-done; !refusedHere(err) {
			t.Fatalf("the second insert at index 9: %v, want the store's refusal", err)
		}
	})

	t.Run("the site row is not emptied", func(t *testing.T) {
		r, _ := openWithHubEpoch(t, "site_a", testEpoch)
		ctx := t.Context()
		s := ownedSlot(t, r)
		atSite(t, r, "site_a")
		if _, err := r.DB().ExecContext(ctx, `UPDATE portal_site SET site = ''`); err == nil {
			t.Fatal("the site row's name was emptied")
		}
		if _, err := r.DB().ExecContext(ctx, `DELETE FROM portal_site`); err == nil {
			t.Fatal("the site row was deleted")
		}
		if _, err := r.DB().ExecContext(ctx, `TRUNCATE portal_site`); err == nil {
			t.Fatal("the site row was truncated")
		}
		if _, err := r.DB().ExecContext(ctx, `UPDATE slots SET lifecycle_class = 'test' WHERE slot_id = $1`, s.SlotID); !refusedHere(err) {
			t.Fatalf("lifecycle at site_a for site_b's slot: %v, want the owner-site refusal", err)
		}
	})

	t.Run("a search_path that puts another portal_site() first", func(t *testing.T) {
		r, dsn := openWithHubEpoch(t, "site_a", testEpoch)
		ctx := t.Context()
		s := ownedSlot(t, r)
		atSite(t, r, "site_a")
		var sp, dbname string
		if err := r.DB().GetContext(ctx, &sp, `SHOW search_path`); err != nil {
			t.Fatal(err)
		}
		if err := r.DB().GetContext(ctx, &dbname, `SELECT current_database()`); err != nil {
			t.Fatal(err)
		}
		if _, err := r.DB().ExecContext(ctx, `CREATE SCHEMA shadow; CREATE FUNCTION shadow.portal_site() RETURNS text LANGUAGE sql AS $$ SELECT ''::text $$`); err != nil {
			t.Fatal(err)
		}
		conn, err := r.DB().Conn(ctx)
		if err != nil {
			t.Fatal(err)
		}
		defer func() { _ = conn.Close() }()
		if _, err := conn.ExecContext(ctx, `SET search_path = shadow, `+sp); err != nil {
			t.Fatal(err)
		}
		if _, err := conn.ExecContext(ctx, `UPDATE slots SET lifecycle_class = 'test', identity_id = 'id-x' WHERE slot_id = $1`, s.SlotID); !refusedHere(err) {
			t.Errorf("session search_path: identity and lifecycle at site_a: %v, want the owner-site refusal", err)
		}
		if _, err := r.DB().ExecContext(ctx, `ALTER ROLE CURRENT_USER IN DATABASE "`+dbname+`" SET search_path = shadow, public`); err != nil {
			t.Fatal(err)
		}
		t.Cleanup(func() {
			_, _ = r.DB().ExecContext(context.WithoutCancel(ctx), `ALTER ROLE CURRENT_USER IN DATABASE "`+dbname+`" RESET ALL`)
		})
		fresh, err := sql.Open("pgx", dsn)
		if err != nil {
			t.Fatal(err)
		}
		defer func() { _ = fresh.Close() }()
		if _, err := fresh.ExecContext(ctx, claimSQL, 3, "sys-a-takes-b"); !refusedHere(err) {
			t.Errorf("role search_path: claim at site_a of site_b's slot 3: %v, want the owner-site refusal", err)
		}
		atSite(t, r, "site_b")
		if _, err := fresh.ExecContext(ctx, `SELECT portal_repair_grant_affiliation('cust-two', 'unit-x', 'unit-y')`); !refusedHere(err) {
			t.Errorf("role search_path: grant affiliation repair at site_b: %v, want the hub-only refusal", err)
		}
		if _, err := r.DB().ExecContext(ctx, `ALTER ROLE CURRENT_USER IN DATABASE "`+dbname+`" RESET ALL`); err != nil {
			t.Fatal(err)
		}
		if _, err := r.DB().ExecContext(ctx, `ALTER DATABASE "`+dbname+`" SET search_path = shadow, public`); err != nil {
			t.Fatal(err)
		}
		t.Cleanup(func() {
			_, _ = r.DB().ExecContext(context.WithoutCancel(ctx), `ALTER DATABASE "`+dbname+`" RESET ALL`)
		})
		viaDB, err := sql.Open("pgx", dsn)
		if err != nil {
			t.Fatal(err)
		}
		defer func() { _ = viaDB.Close() }()
		atSite(t, r, "site_a")
		if _, err := viaDB.ExecContext(ctx, `UPDATE slots SET lifecycle_class = 'test' WHERE slot_id = $1`, s.SlotID); !refusedHere(err) {
			t.Errorf("database search_path: lifecycle at site_a for site_b's slot: %v, want the owner-site refusal", err)
		}
	})
}

// The enrolment guard reads the slot's owner from the stored row: a write of
// the record without the writer functions' marker is refused, and so is one
// that carries the marker at a site that is neither the slot's stored owner
// nor the hub (for an assignment it has re-stamped, or a slot not held); an end of custody runs at any site; once the
// hub has re-stamped an assignment, the owner's write of that assignment's
// record is refused.
func TestEnrolmentGuardReadsTheStoredOwner(t *testing.T) {
	r, _ := openWithHubEpoch(t, "site_a", testEpoch)
	ctx := t.Context()
	s := ownedSlot(t, r) // at site_b, which owns s; the hub is site_a
	enrol := `SELECT portal_enrol_slot($1, 'cust-owner', $2, 'supervised', 'unit-x', '')`
	if _, err := r.DB().ExecContext(ctx, enrol, s.SlotID, "SERVICES"); err != nil {
		t.Fatalf("the owner enrols: %v", err)
	}
	raw := `UPDATE slots SET node_class = $2 WHERE slot_id = $1`
	if _, err := r.DB().ExecContext(ctx, raw, s.SlotID, "RAW"); !refusedHere(err) {
		t.Fatalf("a raw write at the owner: %v, want the refusal", err)
	}

	withMarker := func(t *testing.T, q string, args ...any) error {
		t.Helper()
		tx, err := r.DB().BeginTx(ctx, nil)
		if err != nil {
			t.Fatal(err)
		}
		defer func() { _ = tx.Rollback() }()
		if _, err := tx.ExecContext(ctx, `SELECT goat_installer.enrolment_mark()`); err != nil {
			t.Fatal(err)
		}
		_, err = tx.ExecContext(ctx, q, args...)
		return err
	}
	atSite(t, r, "site_c")
	if err := withMarker(t, raw, s.SlotID, "ROGUE"); !refusedHere(err) {
		t.Fatalf("site_c, holding a marker of its own, writes site_b's record: %v, want the owner-site refusal", err)
	}
	if _, err := r.DB().ExecContext(ctx, `SELECT portal_end_custody('cust-owner')`); err != nil {
		t.Fatalf("an end of custody at site_c: %v", err)
	}
	if got := enrolledBy(t, r, s.SlotID); got != "" {
		t.Fatalf("custody after its end = %q, want none", got)
	}

	// In one transaction at the owner: the writer, then a raw write.
	func() {
		atSite(t, r, "site_b")
		tx, err := r.DB().BeginTx(ctx, nil)
		if err != nil {
			t.Fatal(err)
		}
		defer func() { _ = tx.Rollback() }()
		if _, err := tx.ExecContext(ctx, `SELECT portal_slot_enrolment_put($1, 'cust-owner', 'PUT', 'supervised', 'unit-x', '', 2)`, s.SlotID); err != nil {
			t.Fatalf("the owner's writer: %v", err)
		}
		if _, err := tx.ExecContext(ctx, raw, s.SlotID, "AFTER-PUT"); !refusedHere(err) {
			t.Fatalf("a raw write after the writer in the same transaction: %v, want the refusal", err)
		}
	}()

	atSite(t, r, "site_a")
	if _, err := r.DB().ExecContext(ctx, `SELECT portal_slot_enrolment_put($1, 'cust-hub', 'HUBPUT', 'supervised', 'unit-x', '', 3)`, s.SlotID); !refusedHere(err) {
		t.Fatalf("the hub writes site_b's live record with no re-stamp: %v, want the owner-site refusal", err)
	}
	if _, err := r.DB().ExecContext(ctx, `SELECT portal_restamp_slot($1, 'cust-hub', 'SERVICES', 'supervised', 'unit-x', '', 'operator')`, s.SlotID); err != nil {
		t.Fatalf("the hub re-stamps: %v", err)
	}
	atSite(t, r, "site_b")
	var pgErr *pgconn.PgError
	if err := withMarker(t, raw, s.SlotID, "AFTER"); !errors.As(err, &pgErr) || pgErr.Code != "GP004" {
		t.Fatalf("the owner writes a re-stamped assignment's record: %v, want GP004", err)
	}
}

// At the hub, a slot with no live assignment takes the affiliation repair of
// its record, whichever site's range holds it.
func TestHubRepairsTheAffiliationOfASlotNotHeld(t *testing.T) {
	r, _ := openWithHubEpoch(t, "site_a", testEpoch)
	ctx := t.Context()
	s := ownedSlot(t, r) // at site_b, which owns s; the hub is site_a
	if _, err := r.DB().ExecContext(ctx, `SELECT portal_enrol_slot($1, 'cust-owner', 'SERVICES', 'supervised', 'unit-x', '')`, s.SlotID); err != nil {
		t.Fatalf("the owner enrols: %v", err)
	}
	if _, err := r.DB().ExecContext(ctx, `UPDATE slots SET assigned_to = NULL, assigned_at = NULL, revoked_at = 5 WHERE slot_id = $1`, s.SlotID); err != nil {
		t.Fatalf("the owner revokes: %v", err)
	}
	atSite(t, r, "site_a")
	var n int
	if err := r.DB().GetContext(ctx, &n, `SELECT portal_restamp_affiliation($1, 'unit-x', 'unit-y', 'operator')`, s.SlotID); err != nil || n != 1 {
		t.Fatalf("the hub repairs the affiliation of site_b's revoked slot: %d, %v", n, err)
	}
}
