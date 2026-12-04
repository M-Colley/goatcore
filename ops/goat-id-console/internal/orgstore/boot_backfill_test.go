package orgstore

import (
	"context"
	"testing"

	"github.com/jmoiron/sqlx"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/pgtest"
)

// replicated stands in for Spock's catalog, as the owner tests do: the table
// is listed in spock.replication_set_table, the catalog Open reads.
func replicated(t *testing.T, db *sqlx.DB, table string) {
	t.Helper()
	ctx := context.Background()
	for _, q := range []string{
		`CREATE SCHEMA IF NOT EXISTS spock`,
		`CREATE TABLE IF NOT EXISTS spock.replication_set_table (set_id oid, set_reloid regclass)`,
		`INSERT INTO spock.replication_set_table VALUES (1, to_regclass(quote_ident(current_schema()) || '.' || quote_ident('` + table + `')))`,
	} {
		if _, err := db.ExecContext(ctx, q); err != nil {
			t.Fatalf("%s: %v", q, err)
		}
	}
	t.Cleanup(func() {
		_, _ = db.ExecContext(context.Background(), `DELETE FROM spock.replication_set_table
			WHERE set_reloid = to_regclass(quote_ident(current_schema()) || '.' || quote_ident($1))`, table)
	})
}

// The boot backfills (inventory C37) rewrite orgs once per goatnet, at the hub:
// where orgs replicates, a console at another site opens the registry and
// leaves a legacy org as it was, and the hub's Open rewrites it. Two sites that
// start while cut off would otherwise both rewrite the row, and heal would
// resolve the two updates against each other. Where orgs does not replicate,
// no hub's rewrite can reach the site, so its own Open rewrites the row, as a
// single-site console does.
func TestBootBackfillsRunOnlyAtTheHub(t *testing.T) {
	legacy := func(t *testing.T, s *Store) {
		t.Helper()
		if _, err := s.db.ExecContext(context.Background(),
			`INSERT INTO orgs (id, kind, nation, created_at) VALUES ('legacy-org', 'vendor', 'US', 1)`); err != nil {
			t.Fatalf("seed a legacy org: %v", err)
		}
	}
	facts := func(t *testing.T, s *Store) string {
		t.Helper()
		var got string
		if err := s.db.GetContext(context.Background(), &got,
			`SELECT sector || ' ' || nation FROM orgs WHERE id = 'legacy-org'`); err != nil {
			t.Fatal(err)
		}
		return got
	}

	t.Run("single-site", func(t *testing.T) {
		dsn := pgtest.DSN(t)
		s, err := Open(dsn)
		if err != nil {
			t.Fatal(err)
		}
		legacy(t, s)
		_ = s.Close()
		s2, err := Open(dsn)
		if err != nil {
			t.Fatal(err)
		}
		t.Cleanup(func() { _ = s2.Close() })
		if got := facts(t, s2); got != "commercial USA" {
			t.Fatalf("single-site Open: sector and nation = %q, want %q", got, "commercial USA")
		}
	})

	t.Run("goatnet, orgs not replicated", func(t *testing.T) {
		dsn := pgtest.DSN(t)
		legacy(t, openAt(t, dsn, siteOther))
		if got := facts(t, openAt(t, dsn, siteOther)); got != "commercial USA" {
			t.Fatalf("Open at a site that is not the hub, orgs not replicated: sector and nation = %q, want %q", got, "commercial USA")
		}
	})

	t.Run("goatnet, orgs replicated", func(t *testing.T) {
		dsn := pgtest.DSN(t)
		first := openAt(t, dsn, siteOther)
		legacy(t, first)
		replicated(t, first.db, "orgs")
		b := openAt(t, dsn, siteOther)
		if got := facts(t, b); got != " US" {
			t.Fatalf("Open at a site that is not the hub rewrote the legacy org: sector and nation = %q, want %q", got, " US")
		}
		a := openAt(t, dsn, siteHub)
		if got := facts(t, a); got != "commercial USA" {
			t.Fatalf("Open at the hub: sector and nation = %q, want %q", got, "commercial USA")
		}
	})
}
