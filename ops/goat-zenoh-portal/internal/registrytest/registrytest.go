// Package registrytest gives a test its own Postgres database already at the
// registry's current schema.
//
// Every test that opens a registry used to apply every migration to a fresh
// schema (pgtest.DSN). The DDL is the same each time; replaying it is most of
// what such a test costs. DSN applies it once per server, to a template
// database named for the migrations' content, and clones the template for
// each test (pgtest.TemplateDSN). registry.Open on the clone finds every
// version recorded and applies nothing.
//
// Tests inside package registry cannot import this package (it imports
// registry); they call pgtest.TemplateDSN with registry.Fingerprint and
// registry.Open themselves.
//
// With REGISTRYTEST_SCHEMA set (portal_registry), every database DSN gives
// holds the registry in that schema of a database its bootstrap role owns, as
// a site whose admin stores share goat_admin has it (ADR 1296,
// registry.InstallScriptIn), and the DSN reaches it through search_path. The
// tests that use DSN then run against that layout.
package registrytest

import (
	"context"
	"crypto/sha256"
	"database/sql"
	"encoding/hex"
	"fmt"
	"net/url"
	"os"
	"testing"

	_ "github.com/jackc/pgx/v5/stdlib" // the pgx driver for database/sql

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/pgtest"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registry"
)

// DSN returns the DSN of a new database at the registry's current schema,
// removed when the test ends. The test is skipped when TEST_PG_DSN is unset.
func DSN(t testing.TB) string {
	t.Helper()
	// The template's key covers the install script as well as the
	// migrations, so a template made another way is never reused.
	script, err := installScript()
	if err != nil {
		t.Fatal(err)
	}
	sum := sha256.Sum256([]byte(script))
	dsn := pgtest.TemplateDSN(t, registry.Fingerprint()+"-installed-"+hex.EncodeToString(sum[:8]), Prepare)
	if schema := SharedSchema(); schema != "" {
		// The bootstrap role keeps the shared database; the DSN names the
		// registry's schema, as the store role renders it.
		return withSearchPath(t, dsn, schema)
	}
	// A clone belongs to the role that made it; the schema's owner owns the
	// database, as the installer leaves it.
	db, err := sql.Open("pgx", dsn)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = db.Close() }()
	if _, err := db.Exec(`DO $r$ BEGIN EXECUTE format('ALTER DATABASE %I OWNER TO ` + Owner + `', current_database()); END $r$`); err != nil {
		t.Fatal(err)
	}
	return dsn
}

// EnvSharedSchema names the schema of a shared database the test registries
// are installed in; unset, each is in its own database's public schema.
const EnvSharedSchema = "REGISTRYTEST_SCHEMA"

// SharedSchema is the schema EnvSharedSchema names, or "".
func SharedSchema() string { return os.Getenv(EnvSharedSchema) }

func installScript() (string, error) {
	if schema := SharedSchema(); schema != "" {
		return registry.InstallScriptIn(Owner, Login, schema)
	}
	return registry.InstallScript(Owner, Login)
}

func withSearchPath(t testing.TB, dsn, schema string) string {
	t.Helper()
	u, err := url.Parse(dsn)
	if err != nil {
		t.Fatal(err)
	}
	q := u.Query()
	q.Set("search_path", schema)
	u.RawQuery = q.Encode()
	return u.String()
}

// The roles every test database is installed with, as goat-zenoh-portal-store
// installs a site's: Owner owns the schema and cannot log in; Login is the
// portal's database login (password LoginPassword). Roles are shared by the
// whole Postgres server, so every test uses the same two.
const (
	Owner         = "portal_registry_test_owner"
	Login         = "portal_registry_test_login"
	LoginPassword = "portal-test"
)

// Prepare installs the registry schema into the database at dsn as the
// installer does (registry.InstallScript, run by the bootstrap role dsn connects
// as) and closes it.
func Prepare(dsn string) error {
	return install(dsn)
}

func install(dsn string) error {
	script, err := installScript()
	if err != nil {
		return err
	}
	db, err := sql.Open("pgx", dsn)
	if err != nil {
		return err
	}
	defer func() { _ = db.Close() }()
	// Two test packages may create the roles at once; a duplicate is fine.
	if _, err := db.Exec(`DO $r$ BEGIN
  BEGIN CREATE ROLE ` + Owner + ` NOLOGIN; EXCEPTION WHEN duplicate_object OR unique_violation THEN NULL; END;
  BEGIN CREATE ROLE ` + Login + ` LOGIN PASSWORD '` + LoginPassword + `'; EXCEPTION WHEN duplicate_object OR unique_violation THEN NULL; END;
END $r$`); err != nil {
		return fmt.Errorf("test roles: %w", err)
	}
	if _, err := db.Exec(script); err != nil {
		return fmt.Errorf("install script: %w", err)
	}
	if SharedSchema() != "" {
		// In a shared database the installer, not the script, lets the
		// login connect (goat-zenoh-portal-store, files/registry-schema.sh).
		if _, err := db.Exec(`DO $r$ BEGIN
  EXECUTE format('REVOKE ALL ON DATABASE %I FROM PUBLIC', current_database());
  EXECUTE format('GRANT CONNECT, TEMPORARY ON DATABASE %I TO ` + Login + `', current_database());
END $r$`); err != nil {
			return fmt.Errorf("shared database grants: %w", err)
		}
	}
	return nil
}

// AsPortal installs the schema again on the database at dsn (a clone of the
// template does not keep the database's own grants) and returns a DSN that
// connects as the portal's login.
func AsPortal(t testing.TB, dsn string) string {
	t.Helper()
	if err := install(dsn); err != nil {
		t.Fatal(err)
	}
	u, err := url.Parse(dsn)
	if err != nil {
		t.Fatal(err)
	}
	u.User = url.UserPassword(Login, LoginPassword)
	return u.String()
}

// SiteDSN returns the DSN of a new registry recorded as site, in a goatnet
// whose hub is hub, as the goat-zenoh-portal-store role and the portal's own
// start record them: the installer's hub and site rows, then SetSite and
// SetHub. portal_at_hub() is true there exactly when site is hub.
func SiteDSN(t testing.TB, site, hub string) string {
	t.Helper()
	dsn := DSN(t)
	InstallHub(t, dsn, hub, "", "")
	r, err := registry.Open(dsn)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = r.Close() }()
	RecordSite(t, r.DB(), site)
	ctx := context.Background()
	if err := r.SetSite(ctx, site); err != nil {
		t.Fatal(err)
	}
	if err := r.SetHub(ctx, hub); err != nil {
		t.Fatal(err)
	}
	return dsn
}
