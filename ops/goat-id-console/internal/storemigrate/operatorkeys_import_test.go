package storemigrate

import (
	"errors"
	"path/filepath"
	"slices"
	"strings"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/onboardstore"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/pgstore"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/pgtest"
)

// GHSA-2w7v review r4, finding 1 (fail-to-pass). A checkpoint the pre-Postgres
// console wrote (its schema, no filer recorded anywhere) imports, and a
// request still pending in it cannot be decided by anyone after the import:
// one principal could otherwise approve it alone, revoke it and tombstone an
// arbitrary handle.
func TestImport_pendingOperatorKeyFromSQLiteCannotBeDecided(t *testing.T) {
	ctx := t.Context()
	src := filepath.Join(t.TempDir(), "onboard.db")
	dsn := pgtest.DSN(t)
	writeSQLite(ctx, t, src, Onboard.SQLiteSchema,
		`INSERT INTO operator_keys (id, created_at, handle, email, env, status) VALUES ('opk-pre', 1, 'breakglass', 'x@example.org', 'zagros', 'requested')`)
	if _, err := Import(ctx, Onboard, src, dsn); err != nil {
		t.Fatalf("import of a pre-Postgres checkpoint: %v", err)
	}
	s, err := onboardstore.Open(dsn)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = s.Close() })
	_, err = s.ApproveOperatorKey(ctx, "opk-pre", "onboard-runner", []string{"onboard-runner"})
	if !errors.Is(err, onboardstore.ErrOperatorKeyLegacyRequest) {
		t.Fatalf("approve of an imported pending request: err = %v, want ErrOperatorKeyLegacyRequest", err)
	}

	// A filer row already in the database, written there or replicated from
	// another site, is not adopted by an import: the import refuses a
	// database whose filer table holds any row.
	src2 := filepath.Join(t.TempDir(), "onboard.db")
	dsn2 := pgtest.DSN(t)
	writeSQLite(ctx, t, src2, Onboard.SQLiteSchema,
		`INSERT INTO operator_keys (id, created_at, handle, email, env, status) VALUES ('opk-pre', 1, 'breakglass', 'x@example.org', 'zagros', 'requested')`)
	s2, err := onboardstore.Open(dsn2)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = s2.Close() })
	pg, err := pgstore.Open(ctx, dsn2)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = pg.Close() })
	if _, err := pg.ExecContext(ctx, `INSERT INTO operator_key_requesters (id, requested_by) VALUES ('opk-pre', 'carol')`); err != nil {
		t.Fatal(err)
	}
	_, err = Import(ctx, Onboard, src2, dsn2)
	if err == nil {
		if _, aerr := s2.ApproveOperatorKey(ctx, "opk-pre", "onboard-runner", []string{"onboard-runner"}); aerr == nil {
			t.Fatal("an import adopted a filer row already in the database, and the imported request was approved")
		}
		t.Fatal("an import into a database whose filer table holds a row was accepted")
	}
	if !strings.Contains(err.Error(), "operator_key_requesters") {
		t.Fatalf("import refusal = %v, want it to name operator_key_requesters", err)
	}
}

// The filer table replicates between sites (onboardstore.ReplicatedTables) but
// is never copied by an import or a checkpoint: a request carried over from a
// SQLite checkpoint must keep no filer, as above (GHSA-2w7v).
func TestOnboardCopyList_leavesOutTheReplicatedFilerTable(t *testing.T) {
	for _, tbl := range onboardstore.ReplicatedTables {
		if slices.Contains(Onboard.Tables, tbl) {
			t.Fatalf("storemigrate copies %s; a checkpoint import would carry its rows", tbl)
		}
		if _, ok := Onboard.ExportOrder[tbl]; ok {
			t.Fatalf("storemigrate has an export order for %s", tbl)
		}
	}
}
