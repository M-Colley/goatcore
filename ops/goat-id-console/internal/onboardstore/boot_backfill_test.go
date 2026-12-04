package onboardstore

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

// The boot backfill (inventory C30) recovers org_source once per goatnet, at
// the hub: where onboard_proposals replicates, a console at another site opens
// the store and leaves a legacy proposal as it was, and the hub's Open fills it
// in. Two sites that start while cut off would otherwise both rewrite the row,
// and heal would resolve the two updates against each other. Where the table
// does not replicate, no hub's rewrite can reach the site, so its own Open
// fills the row in, as a single-site console does.
func TestBootBackfillRunsOnlyAtTheHub(t *testing.T) {
	legacy := func(t *testing.T, s *Store) string {
		t.Helper()
		ctx := context.Background()
		p := &Proposal{Sponsor: "op", Env: "zagros", Handle: "legacy", Email: "legacy@example.org", ManifestJSON: "{}", Status: ProposalProposed}
		if err := s.CreateProposal(ctx, p); err != nil {
			t.Fatalf("create: %v", err)
		}
		// The proposal as a console older than org_source left it, and the
		// invite it came from, whose sponsor pinned an org.
		if _, err := s.db.ExecContext(ctx, `UPDATE onboard_proposals SET org_source = '' WHERE id = $1`, p.ID); err != nil {
			t.Fatal(err)
		}
		if _, err := s.db.ExecContext(ctx, `INSERT INTO onboard_invites
			(id, created_at, sponsor, env, token_hash, prebound_json, expires_at, status, consumed_at, proposal_id)
			VALUES ('inv-legacy', 1, 'op', 'zagros', 'hash', '{"org": "legacy-org"}', 2, 'submitted', 1, $1)`, p.ID); err != nil {
			t.Fatalf("seed the invite: %v", err)
		}
		return p.ID
	}
	source := func(t *testing.T, s *Store, id string) string {
		t.Helper()
		var got string
		if err := s.db.GetContext(context.Background(), &got, `SELECT org_source FROM onboard_proposals WHERE id = $1`, id); err != nil {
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
		id := legacy(t, s)
		_ = s.Close()
		s2, err := Open(dsn)
		if err != nil {
			t.Fatal(err)
		}
		t.Cleanup(func() { _ = s2.Close() })
		if got := source(t, s2, id); got != OrgSourceSponsor {
			t.Fatalf("single-site Open: org_source = %q, want %q", got, OrgSourceSponsor)
		}
	})

	t.Run("goatnet, proposals not replicated", func(t *testing.T) {
		dsn := pgtest.DSN(t)
		id := legacy(t, openAt(t, dsn, siteOther))
		if got := source(t, openAt(t, dsn, siteOther), id); got != OrgSourceSponsor {
			t.Fatalf("Open at a site that is not the hub, proposals not replicated: org_source = %q, want %q", got, OrgSourceSponsor)
		}
	})

	t.Run("goatnet, proposals replicated", func(t *testing.T) {
		dsn := pgtest.DSN(t)
		first := openAt(t, dsn, siteOther)
		id := legacy(t, first)
		replicated(t, first.db, "onboard_proposals")
		if got := source(t, openAt(t, dsn, siteOther), id); got != "" {
			t.Fatalf("Open at a site that is not the hub rewrote the legacy proposal: org_source = %q, want empty", got)
		}
		if got := source(t, openAt(t, dsn, siteHub), id); got != OrgSourceSponsor {
			t.Fatalf("Open at the hub: org_source = %q, want %q", got, OrgSourceSponsor)
		}
	})
}
