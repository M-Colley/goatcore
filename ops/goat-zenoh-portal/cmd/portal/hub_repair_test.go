package main

import (
	"database/sql"
	"strings"
	"testing"

	_ "github.com/jackc/pgx/v5/stdlib"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registry"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registrytest"
)

// The two hub repairs run against the registry the portal recorded its site
// in: at the hub they remove the row, and a second run finds none.
func TestHubRepairVerbs(t *testing.T) {
	dsn := registrytest.DSN(t)
	// From version 6 the hub is the server setting goat.hub_site.
	db, err := sql.Open("pgx", dsn)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := db.ExecContext(t.Context(), `DO $$ BEGIN EXECUTE format('ALTER DATABASE %I SET goat.hub_site = %L', current_database(), 'site_a'); END $$`); err != nil {
		t.Fatal(err)
	}
	_ = db.Close()
	r, err := registry.Open(dsn)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = r.Close() })
	ctx := t.Context()
	ranges, err := registry.ParseSlotRanges("site_a:0-1,site_b:2-3")
	if err != nil {
		t.Fatal(err)
	}
	if err := r.EnsureSlotRanges(ctx, ranges); err != nil {
		t.Fatal(err)
	}
	if err := r.SetSite(ctx, "site_a"); err != nil {
		t.Fatal(err)
	}
	if err := r.SetHub(ctx, "site_a"); err != nil {
		t.Fatal(err)
	}
	if _, err := r.DB().ExecContext(ctx, `BEGIN; SET LOCAL session_replication_role = replica;
		INSERT INTO portal_hub_views (site, hub, set_at) VALUES ('site_c', 'site_c', 1); COMMIT`); err != nil {
		t.Fatal(err)
	}

	for _, c := range []struct {
		verb, arg string
	}{{"hub-view-forget", "site_c"}, {"slot-range-remove", "site_b:2-3"}} {
		if err := cmdHubRepair(c.verb, []string{"--db-dsn", dsn, c.arg}); err != nil {
			t.Fatalf("%s %s at the hub: %v", c.verb, c.arg, err)
		}
		if err := cmdHubRepair(c.verb, []string{"--db-dsn", dsn, c.arg}); err == nil || !strings.Contains(err.Error(), "no ") {
			t.Fatalf("%s %s a second time: %v, want nothing to remove", c.verb, c.arg, err)
		}
	}

	for _, c := range []struct {
		args []string
		want string
	}{
		{[]string{"--db-dsn", dsn}, "takes one argument"},
		{[]string{"--db-dsn", dsn, "site_a:0-1,site_b:2-3"}, "want one range"},
		{[]string{"--db-dsn", "", "site_a:0-1"}, "DSN is required"},
	} {
		if err := cmdHubRepair("slot-range-remove", c.args); err == nil || !strings.Contains(err.Error(), c.want) {
			t.Fatalf("slot-range-remove %v: %v, want %q", c.args, err, c.want)
		}
	}
}
