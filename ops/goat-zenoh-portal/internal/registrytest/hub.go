package registrytest

import (
	"context"
	"database/sql"
	"fmt"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"testing"

	_ "github.com/jackc/pgx/v5/stdlib" // the pgx driver for database/sql
)

// InstallHub does what the goat-zenoh-portal-store role does as the database
// postgres role (tasks/hub-record.yml): installs installer/hub.sql into the
// database at dsn, writes its one row, hub and epoch ("" for none; no row at
// all when hub is ""), and lets login ("" for none) call the readers and
// the enrolment writers' mark.
func InstallHub(t testing.TB, dsn, hub, epoch, login string) {
	t.Helper()
	if err := ApplyHub(t, dsn, hub, epoch, login); err != nil {
		t.Fatal(err)
	}
}

// ApplyHub is InstallHub returning the installer's error.
func ApplyHub(t testing.TB, dsn, hub, epoch, login string) error {
	t.Helper()
	_, here, _, ok := runtime.Caller(0)
	if !ok {
		return fmt.Errorf("registrytest: cannot find its own source")
	}
	ddl, err := os.ReadFile(filepath.Join(filepath.Dir(here), "..", "..", "installer", "hub.sql"))
	if err != nil {
		return err
	}
	db, err := sql.Open("pgx", dsn)
	if err != nil {
		return err
	}
	defer func() { _ = db.Close() }()
	// One session, as the role's psql is: hub.sql's first statement makes
	// its names resolve through pg_catalog alone for the rest of it.
	conn, err := db.Conn(context.Background())
	if err != nil {
		return err
	}
	defer func() { _ = conn.Close() }()
	ctx := context.Background()
	if _, err := conn.ExecContext(ctx, string(ddl)); err != nil {
		return fmt.Errorf("install hub.sql: %w", err)
	}
	if _, err := conn.ExecContext(ctx, `DELETE FROM goat_installer.hub`); err != nil {
		return err
	}
	if hub != "" {
		if _, err := conn.ExecContext(ctx, `INSERT INTO goat_installer.hub (site, epoch) VALUES ($1, nullif($2, ''))`, hub, epoch); err != nil {
			return err
		}
	}
	if login != "" {
		q := `"` + strings.ReplaceAll(login, `"`, `""`) + `"`
		if _, err := conn.ExecContext(ctx, `GRANT USAGE ON SCHEMA goat_installer TO `+q+
			`; GRANT EXECUTE ON FUNCTION goat_installer.hub_site(), goat_installer.hub_epoch(), goat_installer.enrolment_mark(),`+
			` goat_installer.enrolment_unmark(), goat_installer.enrolment_marked() TO `+q); err != nil {
			return err
		}
	}
	return nil
}

// InstallSite does what the goat-zenoh-portal-store role does for this site's
// name: installs installer/hub.sql into the database at dsn, writes the site
// record's one row (none when site is ""), and lets login ("" for none) call
// its reader.
func InstallSite(t testing.TB, dsn, site, login string) {
	t.Helper()
	_, here, _, ok := runtime.Caller(0)
	if !ok {
		t.Fatal("registrytest: cannot find its own source")
	}
	ddl, err := os.ReadFile(filepath.Join(filepath.Dir(here), "..", "..", "installer", "hub.sql"))
	if err != nil {
		t.Fatal(err)
	}
	db, err := sql.Open("pgx", dsn)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = db.Close() }()
	conn, err := db.Conn(context.Background())
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = conn.Close() }()
	ctx := context.Background()
	if _, err := conn.ExecContext(ctx, string(ddl)); err != nil {
		t.Fatalf("install hub.sql: %v", err)
	}
	if _, err := conn.ExecContext(ctx, `DELETE FROM goat_installer.site`); err != nil {
		t.Fatal(err)
	}
	if site != "" {
		if _, err := conn.ExecContext(ctx, `INSERT INTO goat_installer.site (name) VALUES ($1)`, site); err != nil {
			t.Fatal(err)
		}
	}
	if login != "" {
		q := `"` + strings.ReplaceAll(login, `"`, `""`) + `"`
		if _, err := conn.ExecContext(ctx, `GRANT USAGE ON SCHEMA goat_installer TO `+q+
			`; GRANT EXECUTE ON FUNCTION goat_installer.site_name() TO `+q); err != nil {
			t.Fatal(err)
		}
	}
}

// Execer is a database handle RecordSite writes through: a *sql.DB, a
// *sql.Conn or a *sqlx.DB.
type Execer interface {
	ExecContext(ctx context.Context, query string, args ...any) (sql.Result, error)
	QueryRowContext(ctx context.Context, query string, args ...any) *sql.Row
}

// RecordSite writes site as this site's name in the installer's record, as the
// goat-zenoh-portal-store role does from goatnet_site (no row when site is
// ""). The handle must be the database's bootstrap role, as the tests' is. A
// database without the installer's record is left as it is. Tests that play
// several sites in one database call it before each SetSite.
func RecordSite(t testing.TB, db Execer, site string) {
	t.Helper()
	ctx := context.Background()
	var present bool
	if err := db.QueryRowContext(ctx, `SELECT to_regclass('goat_installer.site') IS NOT NULL`).Scan(&present); err != nil {
		t.Fatalf("look for the installer's site record: %v", err)
	}
	if !present {
		return
	}
	if _, err := db.ExecContext(ctx, `DELETE FROM goat_installer.site`); err != nil {
		t.Fatalf("clear the installer's site record: %v", err)
	}
	if site == "" {
		return
	}
	if _, err := db.ExecContext(ctx, `INSERT INTO goat_installer.site (name) VALUES ($1)`, site); err != nil {
		t.Fatalf("record site %s: %v", site, err)
	}
}

// TableDigests returns, for every table in the registry's schema (the first
// on dsn's search_path: public, or the shared database's) of the database at
// dsn, the md5 of its rows in a fixed order. Two calls compare equal when
// no row of any table was added, removed or changed between them.
func TableDigests(t testing.TB, dsn string) map[string]string {
	t.Helper()
	db, err := sql.Open("pgx", dsn)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = db.Close() }()
	ctx := context.Background()
	rows, err := db.QueryContext(ctx, `SELECT quote_ident(tablename) FROM pg_tables WHERE schemaname = current_schema() ORDER BY 1`)
	if err != nil {
		t.Fatal(err)
	}
	var tables []string
	for rows.Next() {
		var n string
		if err := rows.Scan(&n); err != nil {
			t.Fatal(err)
		}
		tables = append(tables, n)
	}
	if err := rows.Err(); err != nil {
		t.Fatal(err)
	}
	_ = rows.Close()
	out := make(map[string]string, len(tables))
	for _, n := range tables {
		var d string
		if err := db.QueryRowContext(ctx,
			`SELECT md5(coalesce(string_agg(r::text, E'\n' ORDER BY r::text), '')) FROM `+n+` r`).Scan(&d); err != nil {
			t.Fatalf("digest %s: %v", n, err)
		}
		out[n] = d
	}
	return out
}
