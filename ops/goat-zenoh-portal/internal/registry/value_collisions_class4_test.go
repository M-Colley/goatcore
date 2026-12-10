package registry_test

// The resolution queue (value_collisions, design island-mode-multi-writer.md
// §3.1 class 4) lists the values two sites can each take once while cut off
// (registry schema version 14): an alias with more than one live slot, and a
// custodian whose machines exceed the grant's quota.

import (
	"context"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registry"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registrytest"
)

func openQueue(t *testing.T) *registry.Registry {
	t.Helper()
	r, err := registry.Open(registrytest.DSN(t))
	if err != nil {
		t.Fatalf("open: %v", err)
	}
	t.Cleanup(func() { _ = r.Close() })
	if _, err := r.InitializeSlotPool(t.Context(), "value-collisions-test", 6); err != nil {
		t.Fatal(err)
	}
	return r
}

// queue returns the entries for one value of one table, as "kind detail".
func queue(t *testing.T, r *registry.Registry, table, value string) []string {
	t.Helper()
	var got []string
	if err := r.DB().SelectContext(t.Context(), &got,
		`SELECT kind || ' ' || detail FROM value_collisions WHERE table_name = $1 AND value = $2 ORDER BY 1`,
		table, value); err != nil {
		t.Fatal(err)
	}
	return got
}

// assign gives n free slots to the alias, as one claim at each of n sites does.
func assign(t *testing.T, r *registry.Registry, alias string, n int) []string {
	t.Helper()
	var ids []string
	if err := r.DB().SelectContext(t.Context(), &ids,
		`UPDATE slots SET assigned_to = $1, assigned_at = 1, generation = generation + 1
		  WHERE slot_id IN (SELECT slot_id FROM slots WHERE assigned_to IS NULL ORDER BY idx LIMIT $2)
		 RETURNING slot_id`, alias, n); err != nil {
		t.Fatal(err)
	}
	return ids
}

func TestQueueListsAnAliasHeldByMoreThanOneLiveSlot(t *testing.T) {
	r := openQueue(t)
	assign(t, r, "hl-once", 1)
	if got := queue(t, r, "slots", "hl-once"); len(got) != 0 {
		t.Fatalf("an alias with one live slot is queued: %v", got)
	}
	ids := assign(t, r, "hl-twice", 2)
	if got := queue(t, r, "slots", "hl-twice"); len(got) != 1 || got[0] != "invariant 2 live slots" {
		t.Fatalf("queue for an alias with two live slots = %v, want one 'invariant 2 live slots'", got)
	}
	if _, err := r.DB().ExecContext(t.Context(), `UPDATE slots SET revoked_at = 2 WHERE slot_id = $1`, ids[0]); err != nil {
		t.Fatal(err)
	}
	if got := queue(t, r, "slots", "hl-twice"); len(got) != 0 {
		t.Fatalf("an alias left with one live slot after a revoke is still queued: %v", got)
	}
}

func TestQueueListsACustodianOverTheMachineQuota(t *testing.T) {
	r := openQueue(t)
	ctx := t.Context()
	if _, err := r.DB().ExecContext(ctx, `INSERT INTO machine_grants (custodian, quota, affiliation, granted_by, granted_at, updated_at)
		VALUES ('hq-cust', 1, 'unit', 'operator', 1, 1)`); err != nil {
		t.Fatal(err)
	}
	machines := assign(t, r, "hq-m", 2)
	enrol := func(slot string) {
		t.Helper()
		if _, err := r.DB().ExecContext(ctx, `UPDATE slots SET enrolled_by = 'hq-cust', node_class = 'PROCESSOR',
			autonomy = 'supervised', affiliation = 'unit', enrolled_at = 1 WHERE slot_id = $1`, slot); err != nil {
			t.Fatal(err)
		}
	}
	enrol(machines[0])
	if got := queue(t, r, "machine_grants", "hq-cust"); len(got) != 0 {
		t.Fatalf("a custodian at the quota is queued: %v", got)
	}
	enrol(machines[1])
	if got := queue(t, r, "machine_grants", "hq-cust"); len(got) != 1 || got[0] != "invariant 2 machines on a quota of 1" {
		t.Fatalf("queue for a custodian over the quota = %v, want one 'invariant 2 machines on a quota of 1'", got)
	}
}

// A unique violation Spock logged on apply is in the queue with the value of
// the index that refused it, whatever search_path the function runs with.
func TestQueueListsAUniqueViolationSpockLogged(t *testing.T) {
	r := openQueue(t)
	ctx := t.Context()
	for _, q := range []string{
		`CREATE SCHEMA IF NOT EXISTS spock`,
		`CREATE TABLE IF NOT EXISTS spock.exception_log (table_schema text, table_name text, remote_new_tup jsonb,
			remote_origin integer, retry_errored_at timestamptz, error_message text)`,
	} {
		if _, err := r.DB().ExecContext(ctx, q); err != nil {
			t.Fatalf("%s: %v", q, err)
		}
	}
	t.Cleanup(func() { _, _ = r.DB().ExecContext(context.Background(), `DROP SCHEMA IF EXISTS spock CASCADE`) })
	if _, err := r.DB().ExecContext(ctx, `INSERT INTO spock.exception_log
		(table_schema, table_name, remote_new_tup, remote_origin, retry_errored_at, error_message)
		VALUES (current_schema(), 'vendors', '[{"attname":"prefix","value":"hx-both"},{"attname":"display_name","value":"at b"}]',
		        1, now(), '[SQLSTATE 23505] duplicate key value violates unique constraint "vendors_prefix_key"')`); err != nil {
		t.Fatal(err)
	}
	if got := queue(t, r, "vendors", "hx-both"); len(got) != 1 || got[0] != "collision vendors_prefix_key" {
		t.Fatalf("queue for a prefix Spock refused on apply = %v, want one 'collision vendors_prefix_key'", got)
	}
}
