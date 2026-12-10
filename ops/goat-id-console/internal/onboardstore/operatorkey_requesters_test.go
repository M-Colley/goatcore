package onboardstore

import (
	"context"
	"slices"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/pgtest"
)

// The filer of an operator-key request replicates with the request, so the
// two-person rule can be checked at every site (inventory C27), but through
// its own list: storemigrate copies Tables, and a checkpoint import must still
// carry no filer (GHSA-2w7v).
func TestReplicatedTables_carryTheFilerApartFromTables(t *testing.T) {
	if !slices.Contains(ReplicatedTables, "operator_key_requesters") {
		t.Fatalf("ReplicatedTables = %v, want operator_key_requesters in it", ReplicatedTables)
	}
	for _, tbl := range ReplicatedTables {
		if slices.Contains(Tables, tbl) {
			t.Fatalf("%s is in both Tables and ReplicatedTables; storemigrate would copy it", tbl)
		}
	}
}

// A filer row is never changed or removed once written, at any site: who filed
// a request is what the two-person rule compares the decider against.
func TestOperatorKeyRequesters_insertOnly(t *testing.T) {
	ctx := context.Background()
	dsn := pgtest.DSN(t)
	s, err := Open(dsn)
	if err != nil {
		t.Fatalf("open store: %v", err)
	}
	t.Cleanup(func() { _ = s.Close() })
	row, err := s.RequestOperatorKey(WithOperatorKeyRequester(ctx, "onboard-runner"), &OperatorKey{Handle: "ada", Email: "ada@example.org", Env: "zagros"})
	if err != nil {
		t.Fatal(err)
	}
	if _, err := s.db.ExecContext(ctx, `UPDATE operator_key_requesters SET requested_by = 'approver' WHERE id = $1`, row.ID); err == nil {
		t.Fatal("UPDATE of a filer row was accepted")
	}
	if _, err := s.db.ExecContext(ctx, `UPDATE operator_key_requesters SET id = 'opk-other' WHERE id = $1`, row.ID); err == nil {
		t.Fatal("UPDATE of a filer row's id was accepted")
	}
	if _, err := s.db.ExecContext(ctx, `DELETE FROM operator_key_requesters WHERE id = $1`, row.ID); err == nil {
		t.Fatal("DELETE of a filer row was accepted")
	}
	if got, _ := s.OperatorKey(ctx, row.ID); got.RequestedBy != "onboard-runner" {
		t.Fatalf("RequestedBy = %q, want onboard-runner", got.RequestedBy)
	}
	// Also as replication applies a change: Spock apply runs with
	// session_replication_role = replica, and the trigger fires ALWAYS.
	conn, err := s.db.Connx(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = conn.Close() }()
	if _, err := conn.ExecContext(ctx, `SET session_replication_role = replica`); err != nil {
		t.Fatal(err)
	}
	if _, err := conn.ExecContext(ctx, `UPDATE operator_key_requesters SET requested_by = 'approver' WHERE id = $1`, row.ID); err == nil {
		t.Fatal("UPDATE of a filer row was accepted in replica mode")
	}
	if _, err := conn.ExecContext(ctx, `DELETE FROM operator_key_requesters WHERE id = $1`, row.ID); err == nil {
		t.Fatal("DELETE of a filer row was accepted in replica mode")
	}
	if _, err := conn.ExecContext(ctx, `RESET session_replication_role`); err != nil {
		t.Fatal(err)
	}
	// Opening the store again keeps the guard (it is created idempotently).
	s2, err := Open(dsn)
	if err != nil {
		t.Fatalf("reopen: %v", err)
	}
	t.Cleanup(func() { _ = s2.Close() })
	if _, err := s2.db.ExecContext(ctx, `DELETE FROM operator_key_requesters WHERE id = $1`, row.ID); err == nil {
		t.Fatal("DELETE of a filer row was accepted after a reopen")
	}
}

// The filer row and the key row are written together: a key row that fails
// leaves no filer row behind, and the reverse cannot happen.
func TestRequestOperatorKey_filerAndKeyInOneTransaction(t *testing.T) {
	ctx := context.Background()
	s := opStore(t)
	if _, err := s.db.ExecContext(ctx, `
		CREATE FUNCTION test_refuse_key() RETURNS trigger LANGUAGE plpgsql AS $$
		BEGIN RAISE EXCEPTION 'test: key row refused'; END $$;
		CREATE TRIGGER test_refuse_key BEFORE INSERT ON operator_keys FOR EACH ROW EXECUTE FUNCTION test_refuse_key();`); err != nil {
		t.Fatal(err)
	}
	if _, err := s.RequestOperatorKey(WithOperatorKeyRequester(ctx, "onboard-runner"), &OperatorKey{Handle: "ada", Email: "ada@example.org", Env: "zagros"}); err == nil {
		t.Fatal("request accepted although its key row was refused")
	}
	var n int
	if err := s.db.GetContext(ctx, &n, `SELECT count(*) FROM operator_key_requesters`); err != nil {
		t.Fatal(err)
	}
	if n != 0 {
		t.Fatalf("filer rows left by a refused request = %d, want 0", n)
	}
}
