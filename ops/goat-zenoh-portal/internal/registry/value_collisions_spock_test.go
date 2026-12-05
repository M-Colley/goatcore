package registry_test

import (
	"database/sql"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registry"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registrytest"
)

// A unique-key conflict that Spock's apply logged for a registry table is in
// the resolution queue, with the value that collided, whatever search_path the
// queue's function runs with (schema version 18 pins it). The vendors prefix
// index is unique until version 26 and keeps its name after, so a conflict
// logged on it before then still reads its value.
func TestValueCollisionsListsASpockUniqueConflict(t *testing.T) {
	dsn := registrytest.DSN(t)
	admin, err := sql.Open("pgx", dsn)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = admin.Close() }()
	ctx := t.Context()
	var idx string
	if err := admin.QueryRowContext(ctx, `
		SELECT c.relname FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid
		 WHERE i.indrelid = 'public.vendors'::regclass AND NOT i.indisprimary
		   AND i.indnatts = 1
		   AND (SELECT a.attname FROM pg_attribute a WHERE a.attrelid = i.indrelid AND a.attnum = i.indkey[0]) = 'prefix'`).Scan(&idx); err != nil {
		t.Fatalf("the vendors prefix index: %v", err)
	}
	for _, s := range []string{
		`CREATE SCHEMA spock`,
		`CREATE TABLE spock.exception_log (table_schema text, table_name text, remote_new_tup jsonb,
		   remote_origin oid, retry_errored_at timestamptz, error_message text)`,
		`INSERT INTO spock.exception_log VALUES ('public', 'vendors',
		   '[{"attname": "prefix", "value": "genet"}]', 1, now(),
		   'ERROR: duplicate key value violates unique constraint "` + idx + `" (SQLSTATE 23505)')`,
		`GRANT USAGE ON SCHEMA spock TO ` + registrytest.Login,
		`GRANT SELECT ON spock.exception_log TO ` + registrytest.Login,
	} {
		if _, err := admin.ExecContext(ctx, s); err != nil {
			t.Fatalf("%q: %v", s, err)
		}
	}
	r, err := registry.Open(dsn)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = r.Close() }()
	q, err := r.ValueCollisions(ctx)
	if err != nil {
		t.Fatal(err)
	}
	for _, c := range q {
		if c.Kind == "collision" && c.Table == "vendors" && c.Value == "genet" {
			return
		}
	}
	t.Fatalf("queue = %+v, %v; want the vendors prefix collision genet", q, err)
}
