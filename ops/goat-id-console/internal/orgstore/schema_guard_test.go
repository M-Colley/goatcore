package orgstore

import (
	"errors"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/pgstore"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/pgtest"
)

// The org registry refuses a database at a schema version above the highest
// this binary reads, and writes nothing to it.
func TestOpenRefusesANewerSchema(t *testing.T) {
	knownMax := pgstore.MaxVersion(Migrations)
	for _, migratedFirst := range []bool{true, false} {
		dsn := pgtest.DSN(t)
		if migratedFirst {
			s, err := Open(dsn)
			if err != nil {
				t.Fatal(err)
			}
			_ = s.Close()
		}
		pgtest.StampSchemaVersion(t, dsn, knownMax+1)
		before := pgtest.Snapshot(t, dsn)

		s, err := Open(dsn)
		if err == nil {
			_ = s.Close()
			t.Fatalf("migratedFirst=%v: Open succeeded on a schema version above the highest this binary reads", migratedFirst)
		}
		var tooNew *pgstore.SchemaTooNewError
		if !errors.As(err, &tooNew) || tooNew.Have != knownMax+1 || tooNew.Max != knownMax {
			t.Fatalf("migratedFirst=%v: err = %v, want a *pgstore.SchemaTooNewError with Have %d and Max %d", migratedFirst, err, knownMax+1, knownMax)
		}
		if after := pgtest.Snapshot(t, dsn); after != before {
			t.Fatalf("migratedFirst=%v: the refused Open changed the database:\nbefore:\n%s\nafter:\n%s", migratedFirst, before, after)
		}
	}
}
