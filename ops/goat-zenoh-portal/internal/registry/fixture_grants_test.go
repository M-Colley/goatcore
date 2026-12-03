package registry_test

import (
	"context"
	"testing"

	"github.com/jmoiron/sqlx"
)

// fixtureUpdateGrants runs an UPDATE of grants that a test needs to set up a
// past it cannot make through the API (a grant dated before a fix, an expiry
// in the past). grants rows are insert-only from schema version 5, so the
// insert-only trigger is turned off for that one statement, in one
// transaction, and back on before the commit.
func fixtureUpdateGrants(t *testing.T, db *sqlx.DB, q string, a ...any) {
	t.Helper()
	ctx := context.Background()
	tx, err := db.BeginTxx(ctx, nil)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = tx.Rollback() }()
	for _, stmt := range []struct {
		q string
		a []any
	}{
		{`ALTER TABLE grants DISABLE TRIGGER grants_insert_only`, nil},
		{q, a},
		{`ALTER TABLE grants ENABLE ALWAYS TRIGGER grants_insert_only`, nil},
	} {
		if _, err := tx.ExecContext(ctx, stmt.q, stmt.a...); err != nil {
			t.Fatal(err)
		}
	}
	if err := tx.Commit(); err != nil {
		t.Fatal(err)
	}
}
