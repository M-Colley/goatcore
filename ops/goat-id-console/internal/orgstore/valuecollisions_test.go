package orgstore

import (
	"context"
	"fmt"
	"testing"
	"time"

	"github.com/jmoiron/sqlx"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/pgtest"
)

// An org slug and an alias two sites each registered while cut off are each
// one entry in the queue, read from the resolution Spock records when it keeps
// one row by last write (inventory C31, C34). The test stands in for Spock's
// table with the columns the view reads; the partition harness scenario
// console-c4-org-slug-both-sides reads Spock's own.
func TestOrgSlugResolutionIsListedBySlug(t *testing.T) {
	ctx := context.Background()
	a := openAt(t, pgtest.DSN(t), siteHub)
	slug := fmt.Sprintf("h-%d", time.Now().UnixNano())
	count := func(table, value string) int {
		t.Helper()
		var n int
		if err := a.db.GetContext(ctx, &n,
			`SELECT count(*) FROM value_collisions WHERE table_name = $1 AND value = $2`, table, value); err != nil {
			t.Fatalf("read value_collisions: %v", err)
		}
		return n
	}
	if n := count("orgs", slug); n != 0 {
		t.Fatalf("before any resolution: %d entries for %s, want 0", n, slug)
	}
	orgTuple := fmt.Sprintf(`{"id":%q,"display_name":"registered at b","kind":"vendor"}`, slug)
	aliasTuple := fmt.Sprintf(`{"alias":%q,"org_id":%q,"kind":"name-variant"}`, slug+"-alias", slug)
	spockResolutionsStandIn(t, a.db)
	if _, err := a.db.ExecContext(ctx, `INSERT INTO spock.resolutions (relname, conflict_type, remote_tuple, remote_origin, log_time)
		VALUES ('public.orgs', 'insert_exists', $1, 1, now()), ('org_aliases', 'insert_exists', $2, 1, now())`, orgTuple, aliasTuple); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		_, _ = a.db.ExecContext(context.Background(), `DELETE FROM spock.resolutions WHERE remote_tuple IN ($1, $2)`, orgTuple, aliasTuple)
	})
	if n := count("orgs", slug); n != 1 {
		t.Fatalf("org %s: %d entries, want 1", slug, n)
	}
	if n := count("org_aliases", slug+"-alias"); n != 1 {
		t.Fatalf("alias %s-alias: %d entries, want 1", slug, n)
	}
}

// spockResolutionsStandIn: as the onboarding store's test helper of that name.
func spockResolutionsStandIn(t *testing.T, db *sqlx.DB) {
	t.Helper()
	tx, err := db.BeginTxx(context.Background(), nil)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = tx.Rollback() }()
	for _, q := range []string{
		`SELECT pg_advisory_xact_lock(hashtext('spock stand-in'))`,
		`CREATE SCHEMA IF NOT EXISTS spock`,
		`CREATE TABLE IF NOT EXISTS spock.resolutions (relname text, conflict_type text, remote_tuple text, remote_origin integer, log_time timestamptz)`,
	} {
		if _, err := tx.ExecContext(context.Background(), q); err != nil {
			t.Fatalf("%s: %v", q, err)
		}
	}
	if err := tx.Commit(); err != nil {
		t.Fatal(err)
	}
}
