package pgtest

import (
	"context"
	"crypto/rand"
	"crypto/sha256"
	"database/sql"
	"encoding/hex"
	"fmt"
	"net/url"
	"os"
	"strings"
	"sync"
	"testing"
)

// templateLock serializes template creation across every test process on
// one server (go test runs one process per package, in parallel).
// Arbitrary but fixed.
const templateLock int64 = 0x676f61745f746d70 // "goat_tmp"

var (
	templatesMu sync.Mutex
	templates   = map[string]string{} // fingerprint -> template database name
)

// TemplateDSN gives the test its own database, cloned from a template that
// prepare built once. The template is named for fingerprint, which must change
// whenever what prepare builds changes (a hash of the schema's DDL, say): a
// server keeps one template per fingerprint and every later test process
// reuses it. prepare receives the template's DSN and must close every
// connection it opened before it returns, or the clone is refused.
//
// Each call creates a database with CREATE DATABASE ... TEMPLATE, which copies
// the template's files instead of replaying its DDL, registers its removal
// with t.Cleanup, and returns its DSN. Two tests never share a row: each has
// its own database, as each had its own schema under DSN.
//
// When TEST_PG_DSN is unset the test is skipped, as with DSN.
func TemplateDSN(t testing.TB, fingerprint string, prepare func(dsn string) error) string {
	t.Helper()
	base := os.Getenv(EnvDSN)
	if base == "" {
		t.Skipf("%s is not set: this test needs a Postgres server (CI runs it against a postgres:16 service container)", EnvDSN)
	}
	u, err := url.Parse(base)
	if err != nil || (u.Scheme != "postgres" && u.Scheme != "postgresql") {
		t.Fatalf("%s must be a postgres:// URL: %q", EnvDSN, base)
	}
	ctx := t.Context()
	admin, err := sql.Open("pgx", base)
	if err != nil {
		t.Fatalf("open %s: %v", EnvDSN, err)
	}
	defer func() { _ = admin.Close() }() //nolint:errcheck // test helper

	tmpl, err := ensureTemplate(ctx, admin, u, fingerprint, prepare)
	if err != nil {
		t.Fatalf("test template database: %v", err)
	}

	var b [6]byte
	if _, err := rand.Read(b[:]); err != nil {
		t.Fatal(err)
	}
	name := "pgt_" + hex.EncodeToString(b[:])
	if _, err := admin.ExecContext(ctx, `CREATE DATABASE `+name+` TEMPLATE `+tmpl); err != nil {
		t.Fatalf("clone test database from %s: %v", tmpl, err)
	}
	t.Cleanup(func() {
		drop, err := sql.Open("pgx", base)
		if err != nil {
			t.Logf("drop test database %s: %v", name, err)
			return
		}
		defer func() { _ = drop.Close() }() //nolint:errcheck // test teardown
		// t.Context is already canceled when cleanups run.
		if _, err := drop.ExecContext(context.WithoutCancel(ctx), `DROP DATABASE IF EXISTS `+name+` WITH (FORCE)`); err != nil {
			t.Logf("drop test database %s: %v", name, err)
		}
	})
	return withDatabase(u, name)
}

// ensureTemplate returns the template database for fingerprint, building it
// under the server-wide lock the first time any process asks for it. A
// template is built under a temporary name and renamed into place only when
// prepare succeeded, so a process killed half way leaves no template that
// looks finished.
func ensureTemplate(ctx context.Context, admin *sql.DB, u *url.URL, fingerprint string, prepare func(dsn string) error) (string, error) {
	sum := sha256.Sum256([]byte(fingerprint))
	name := "pgt_tmpl_" + hex.EncodeToString(sum[:8])

	templatesMu.Lock()
	defer templatesMu.Unlock()
	if got, ok := templates[fingerprint]; ok {
		return got, nil
	}
	conn, err := admin.Conn(ctx)
	if err != nil {
		return "", err
	}
	defer func() { _ = conn.Close() }() //nolint:errcheck // returns the connection to the pool
	if _, err := conn.ExecContext(ctx, `SELECT pg_advisory_lock($1)`, templateLock); err != nil {
		return "", fmt.Errorf("template lock: %w", err)
	}
	defer func() {
		_, _ = conn.ExecContext(context.WithoutCancel(ctx), `SELECT pg_advisory_unlock($1)`, templateLock)
	}() //nolint:errcheck // released with the session anyway

	var exists bool
	if err := conn.QueryRowContext(ctx, `SELECT EXISTS (SELECT 1 FROM pg_database WHERE datname = $1)`, name).Scan(&exists); err != nil {
		return "", err
	}
	if !exists {
		var b [4]byte
		if _, err := rand.Read(b[:]); err != nil {
			return "", err
		}
		building := name + "_" + hex.EncodeToString(b[:])
		if _, err := conn.ExecContext(ctx, `CREATE DATABASE `+building); err != nil {
			return "", fmt.Errorf("create %s: %w", building, err)
		}
		if err := prepare(withDatabase(u, building)); err != nil {
			_, _ = conn.ExecContext(context.WithoutCancel(ctx), `DROP DATABASE IF EXISTS `+building+` WITH (FORCE)`) //nolint:errcheck // the prepare error is the one worth reporting
			return "", fmt.Errorf("prepare %s: %w", building, err)
		}
		if _, err := conn.ExecContext(ctx, `ALTER DATABASE `+building+` RENAME TO `+name); err != nil {
			return "", fmt.Errorf("rename %s to %s: %w", building, name, err)
		}
	}
	templates[fingerprint] = name
	return name, nil
}

// withDatabase is u with its database (the URL path) replaced and any
// search_path parameter removed, so the database's own default applies.
func withDatabase(u *url.URL, db string) string {
	c := *u
	c.Path = "/" + db
	q := c.Query()
	q.Del("search_path")
	c.RawQuery = q.Encode()
	return strings.TrimSuffix(c.String(), "?")
}
