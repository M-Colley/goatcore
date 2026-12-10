package registry_test

// The registry in its own schema of a database shared with goat's other admin
// stores (ADR 1296 D1, registry.InstallScriptIn): the database stays its
// bootstrap role's, the schema belongs to the owner role, and the portal's
// login reaches the registry through search_path in its connection string. A
// registry copied there from its own database's public schema
// (ops/postgres/admin-stores-merge/merge.sh) is brought to read its tables
// where they now are.

import (
	"context"
	"crypto/rand"
	"database/sql"
	"encoding/hex"
	"net/url"
	"os"
	"strings"
	"testing"

	_ "github.com/jackc/pgx/v5/stdlib"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/pgtest"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registry"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registrytest"
)

const sharedSchema = "portal_registry"

// sharedDatabase creates an empty database the bootstrap role owns, with the
// test roles, removed when the test ends, and returns its DSN as that role.
func sharedDatabase(t *testing.T) string {
	t.Helper()
	base := os.Getenv(pgtest.EnvDSN)
	if base == "" {
		t.Skipf("%s is not set: this test needs a Postgres server", pgtest.EnvDSN)
	}
	u, err := url.Parse(base)
	if err != nil {
		t.Fatal(err)
	}
	admin, err := sql.Open("pgx", base)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = admin.Close() }()
	var b [6]byte
	if _, err := rand.Read(b[:]); err != nil {
		t.Fatal(err)
	}
	name := "goat_admin_" + hex.EncodeToString(b[:])
	if _, err := admin.Exec(`CREATE DATABASE ` + name + ` TEMPLATE template0`); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		d, err := sql.Open("pgx", base)
		if err != nil {
			return
		}
		defer func() { _ = d.Close() }()
		_, _ = d.Exec(`DROP DATABASE IF EXISTS ` + name + ` WITH (FORCE)`)
	})
	if _, err := admin.Exec(`DO $r$ BEGIN
  BEGIN CREATE ROLE ` + registrytest.Owner + ` NOLOGIN; EXCEPTION WHEN duplicate_object OR unique_violation THEN NULL; END;
  BEGIN CREATE ROLE ` + registrytest.Login + ` LOGIN PASSWORD '` + registrytest.LoginPassword + `'; EXCEPTION WHEN duplicate_object OR unique_violation THEN NULL; END;
END $r$`); err != nil {
		t.Fatal(err)
	}
	c := *u
	c.Path = "/" + name
	q := c.Query()
	q.Del("search_path")
	c.RawQuery = q.Encode()
	return c.String()
}

func execAll(t *testing.T, dsn string, stmts ...string) {
	t.Helper()
	db, err := sql.Open("pgx", dsn)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = db.Close() }()
	for _, s := range stmts {
		if _, err := db.Exec(s); err != nil {
			t.Fatalf("%s: %v", strings.SplitN(s, "\n", 2)[0], err)
		}
	}
}

func installShared(t *testing.T, dsn string) error {
	t.Helper()
	script, err := registry.InstallScriptIn(registrytest.Owner, registrytest.Login, sharedSchema)
	if err != nil {
		t.Fatal(err)
	}
	db, err := sql.Open("pgx", dsn)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = db.Close() }()
	if _, err := db.Exec(script); err != nil {
		return err
	}
	// The installer's part in a shared database: the login may connect.
	_, err = db.Exec(`DO $r$ BEGIN
  EXECUTE format('REVOKE ALL ON DATABASE %I FROM PUBLIC', current_database());
  EXECUTE format('GRANT CONNECT, TEMPORARY ON DATABASE %I TO ` + registrytest.Login + `', current_database());
END $r$`)
	return err
}

// asLogin is dsn as the portal's login, reaching the registry's schema
// through search_path, as the store role renders PORTAL_DB_DSN.
func asLogin(t *testing.T, dsn string) string {
	t.Helper()
	u, err := url.Parse(dsn)
	if err != nil {
		t.Fatal(err)
	}
	u.User = url.UserPassword(registrytest.Login, registrytest.LoginPassword)
	q := u.Query()
	q.Set("search_path", sharedSchema)
	u.RawQuery = q.Encode()
	return u.String()
}

func runTheRegistry(t *testing.T, dsn, person string) {
	t.Helper()
	r, err := registry.Open(asLogin(t, dsn))
	if err != nil {
		t.Fatalf("the portal login opening the registry in %s: %v", sharedSchema, err)
	}
	defer func() { _ = r.Close() }()
	ctx := t.Context()
	if err := r.SetSite(ctx, ""); err != nil {
		t.Fatalf("recording its site: %v", err)
	}
	if _, err := r.InitializeSlotPool(ctx, "galaxy-test", 2); err != nil {
		t.Fatalf("filling the slot pool: %v", err)
	}
	if _, err := r.AllocateSlot(ctx, person); err != nil {
		t.Fatalf("claiming a slot: %v", err)
	}
	if _, err := r.RunStartFills(ctx); err != nil {
		t.Fatalf("running the start fills: %v", err)
	}
}

func queryString(t *testing.T, dsn, q string) string {
	t.Helper()
	db, err := sql.Open("pgx", dsn)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = db.Close() }()
	var s sql.NullString
	if err := db.QueryRowContext(context.Background(), q).Scan(&s); err != nil {
		t.Fatalf("%s: %v", q, err)
	}
	return s.String
}

// What the shared layout must hold: the database the bootstrap role's, the
// schema and everything in it the owner role's, nothing in public, every
// function's search_path naming the registry's schema, and the login unable
// to create anywhere.
func checkSharedLayout(t *testing.T, dsn string) {
	t.Helper()
	for _, c := range []struct{ what, q, want string }{
		{"the database's owner", `SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = current_database()`, "postgres"},
		{"the schema's owner", `SELECT pg_get_userbyid(nspowner) FROM pg_namespace WHERE nspname = '` + sharedSchema + `'`, registrytest.Owner},
		{"objects another role owns", `SELECT count(*) FROM pg_class WHERE relnamespace = '` + sharedSchema + `'::regnamespace AND pg_get_userbyid(relowner) <> '` + registrytest.Owner + `'`, "0"},
		{"relations in public", `SELECT count(*) FROM pg_class WHERE relnamespace = 'public'::regnamespace`, "0"},
		{"functions whose search_path names public", `SELECT count(*) FROM pg_proc p, unnest(p.proconfig) c WHERE p.pronamespace = '` + sharedSchema + `'::regnamespace AND c LIKE 'search_path=%' AND c ~ '(=|, )public(,|$)'`, "0"},
		{"functions whose search_path does not name the schema", `SELECT count(*) FROM pg_proc p WHERE p.pronamespace = '` + sharedSchema + `'::regnamespace AND p.prokind IN ('f', 'p') AND NOT EXISTS (SELECT 1 FROM unnest(p.proconfig) c WHERE c ~ '^search_path=pg_catalog, ` + sharedSchema + `, pg_temp$')`, "0"},
		{"the login may create in the database", `SELECT has_database_privilege('` + registrytest.Login + `', current_database(), 'CREATE')::text`, "false"},
		{"the login may create in the schema", `SELECT has_schema_privilege('` + registrytest.Login + `', '` + sharedSchema + `', 'CREATE')::text`, "false"},
		{"the login may use public", `SELECT has_schema_privilege('` + registrytest.Login + `', 'public', 'USAGE')::text`, "false"},
	} {
		if got := queryString(t, dsn, c.q); got != c.want {
			t.Errorf("%s: got %s, want %s", c.what, got, c.want)
		}
	}
}

func TestTheRegistryRunsInItsSchemaOfASharedDatabase(t *testing.T) {
	dsn := sharedDatabase(t)
	execAll(t, dsn, `REVOKE ALL ON SCHEMA public FROM PUBLIC`)
	if err := installShared(t, dsn); err != nil {
		t.Fatalf("install: %v", err)
	}
	checkSharedLayout(t, dsn)
	runTheRegistry(t, dsn, "person-a")
	// A second install changes nothing and the registry still runs.
	if err := installShared(t, dsn); err != nil {
		t.Fatalf("second install: %v", err)
	}
	checkSharedLayout(t, dsn)
	runTheRegistry(t, dsn, "person-b")
}

// A registry copied from its own database's public schema keeps function
// search_path settings that name public. The install names its schema in
// their place, and the registry runs from there with its rows.
func TestARegistryCopiedFromPublicIsInstalledWhereItIs(t *testing.T) {
	dsn := sharedDatabase(t)
	script, err := registry.InstallScript(registrytest.Owner, registrytest.Login)
	if err != nil {
		t.Fatal(err)
	}
	execAll(t, dsn, script)
	before := queryString(t, dsn, `SELECT count(*) FROM pg_proc p, unnest(p.proconfig) c WHERE p.pronamespace = 'public'::regnamespace AND c ~ '^search_path=pg_catalog, public, pg_temp$'`)
	if before == "0" {
		t.Fatal("the reference install has no function whose search_path names public")
	}
	// Where merge.sh leaves it: the schema renamed in a database the
	// bootstrap role owns, an empty public beside it.
	execAll(t, dsn,
		`DO $r$ BEGIN EXECUTE format('ALTER DATABASE %I OWNER TO postgres', current_database()); END $r$`,
		`ALTER SCHEMA public RENAME TO `+sharedSchema,
		`ALTER SCHEMA `+sharedSchema+` OWNER TO `+registrytest.Owner,
		`CREATE SCHEMA public`,
		`REVOKE ALL ON SCHEMA public FROM PUBLIC`,
		`INSERT INTO `+sharedSchema+`.govern_meta (key, value, updated_at) VALUES ('carried', 'v', 1)`)
	if err := installShared(t, dsn); err != nil {
		t.Fatalf("install over the copied registry: %v", err)
	}
	checkSharedLayout(t, dsn)
	if got := queryString(t, asLogin(t, dsn), `SELECT value FROM govern_meta WHERE key = 'carried'`); got != "v" {
		t.Errorf("the carried row read as the login: %q", got)
	}
	runTheRegistry(t, dsn, "person-a")
}

func TestASchemaAnotherRoleOwnsIsRefused(t *testing.T) {
	dsn := sharedDatabase(t)
	execAll(t, dsn, `CREATE SCHEMA `+sharedSchema+` AUTHORIZATION `+registrytest.Login)
	err := installShared(t, dsn)
	if err == nil || !strings.Contains(err.Error(), "not to the registry's owner role") {
		t.Fatalf("install into a schema the login owns: %v", err)
	}
	if got := queryString(t, dsn, `SELECT count(*) FROM pg_class WHERE relnamespace = '`+sharedSchema+`'::regnamespace`); got != "0" {
		t.Errorf("the refused install left %s relations", got)
	}
}

func TestInstallScriptInRefusesPublicAndBadNames(t *testing.T) {
	for _, s := range []string{"public", "", "Portal", "a-b", "1x", `x"y`} {
		if _, err := registry.InstallScriptIn("o", "l", s); err == nil {
			t.Errorf("schema %q accepted", s)
		}
	}
}
