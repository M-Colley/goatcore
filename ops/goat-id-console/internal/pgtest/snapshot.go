package pgtest

import (
	"context"
	"database/sql"
	"strconv"
	"strings"
	"testing"
)

// Snapshot describes the schema a DSN from this package points at: every
// table with its row count, every column, and the recorded schema versions.
// Two equal snapshots mean nothing was created, altered, inserted or deleted
// between them. A test takes one before and one after an operation that must
// not write.
func Snapshot(t testing.TB, dsn string) string {
	t.Helper()
	db, err := sql.Open("pgx", dsn)
	if err != nil {
		t.Fatalf("snapshot: open: %v", err)
	}
	defer func() { _ = db.Close() }() //nolint:errcheck // test read
	ctx := context.Background()
	var out strings.Builder
	rows, err := db.QueryContext(ctx, `SELECT table_name, column_name, data_type FROM information_schema.columns
		WHERE table_schema = current_schema() ORDER BY table_name, column_name`)
	if err != nil {
		t.Fatalf("snapshot: columns: %v", err)
	}
	defer func() { _ = rows.Close() }() //nolint:errcheck // test read
	var tables []string
	seen := map[string]bool{}
	for rows.Next() {
		var table, col, typ string
		if err := rows.Scan(&table, &col, &typ); err != nil {
			t.Fatalf("snapshot: scan: %v", err)
		}
		out.WriteString(table + "." + col + " " + typ + "\n")
		if !seen[table] {
			seen[table] = true
			tables = append(tables, table)
		}
	}
	if err := rows.Err(); err != nil {
		t.Fatalf("snapshot: columns: %v", err)
	}
	for _, table := range tables {
		// table comes from information_schema, never from input.
		var n int
		if err := db.QueryRowContext(ctx, `SELECT COUNT(*) FROM "`+table+`"`).Scan(&n); err != nil {
			t.Fatalf("snapshot: count %s: %v", table, err)
		}
		out.WriteString(table + " rows " + strconv.Itoa(n) + "\n")
	}
	if seen["schema_migrations"] {
		vrows, err := db.QueryContext(ctx, `SELECT version FROM schema_migrations ORDER BY version`)
		if err != nil {
			t.Fatalf("snapshot: versions: %v", err)
		}
		defer func() { _ = vrows.Close() }() //nolint:errcheck // test read
		for vrows.Next() {
			var v int
			if err := vrows.Scan(&v); err != nil {
				t.Fatalf("snapshot: scan version: %v", err)
			}
			out.WriteString("version " + strconv.Itoa(v) + "\n")
		}
		if err := vrows.Err(); err != nil {
			t.Fatalf("snapshot: versions: %v", err)
		}
	}
	return out.String()
}

// StampSchemaVersion records version as applied in the DSN's schema, creating
// schema_migrations when the database has none: the state a later image
// leaves behind.
func StampSchemaVersion(t testing.TB, dsn string, version int) {
	t.Helper()
	db, err := sql.Open("pgx", dsn)
	if err != nil {
		t.Fatalf("stamp: open: %v", err)
	}
	defer func() { _ = db.Close() }() //nolint:errcheck // test write
	ctx := context.Background()
	if _, err := db.ExecContext(ctx, `CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, applied_at BIGINT NOT NULL)`); err != nil {
		t.Fatalf("stamp: create schema_migrations: %v", err)
	}
	if _, err := db.ExecContext(ctx, `INSERT INTO schema_migrations (version, applied_at) VALUES ($1, 0)`, version); err != nil {
		t.Fatalf("stamp: version %d: %v", version, err)
	}
}
