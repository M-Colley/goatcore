package orgstore

import (
	"context"
	"testing"

	"github.com/jmoiron/sqlx"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/pgtest"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/siteid"
)

// everyRow is the scope of a backfill run as single-site: every org.
func everyRow(args []any) (string, []any) { return "", args }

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

// The boot backfills (inventory C37) rewrite each org once per goatnet: where
// orgs replicates, at the org's owner site, and an org with no owner at the
// hub; another site's Open leaves it as it was. Two sites that both rewrote a
// row would conflict on heal, and a rewrite committed after the owner's edit
// made while cut off would replace that edit. Where orgs does not replicate,
// no other site's rewrite can reach the row, so each site's Open rewrites
// every org, as a single-site console does.
func TestBootBackfillsRunAtTheOwnerSite(t *testing.T) {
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

	// Where orgs replicates, each org is backfilled at its owner site, an org
	// with no owner at the hub: a backfill writes the whole row, so a rewrite
	// at another site that commits after the owner's edit made while cut off
	// would replace that edit on heal.
	for _, tc := range []struct {
		name, owner string
		other, at   siteid.Identity
	}{
		{"goatnet, orgs replicated, owned by a site that is not the hub", "site_b", siteHub, siteOther},
		{"goatnet, orgs replicated, owned by the hub", "site_a", siteOther, siteHub},
		{"goatnet, orgs replicated, no owner", "", siteOther, siteHub},
	} {
		t.Run(tc.name, func(t *testing.T) {
			dsn := pgtest.DSN(t)
			first := openAt(t, dsn, tc.other)
			legacy(t, first)
			if _, err := first.db.ExecContext(context.Background(), `UPDATE orgs SET owner_site = $1 WHERE id = 'legacy-org'`, tc.owner); err != nil {
				t.Fatal(err)
			}
			replicated(t, first.db, "orgs")
			if got := facts(t, openAt(t, dsn, tc.other)); got != " US" {
				t.Fatalf("Open at %s rewrote an org owned by %q: sector and nation = %q, want %q", tc.other.Site, tc.owner, got, " US")
			}
			if got := facts(t, openAt(t, dsn, tc.at)); got != "commercial USA" {
				t.Fatalf("Open at %s, an org owned by %q: sector and nation = %q, want %q", tc.at.Site, tc.owner, got, "commercial USA")
			}
		})
	}
}
