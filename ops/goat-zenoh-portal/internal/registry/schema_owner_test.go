package registry_test

// The registry's schema belongs to a role that cannot log in, installed by
// the database's bootstrap role (registry.InstallScript); the portal's own login
// holds DML on the tables and EXECUTE on the functions it calls, and nothing
// that changes the schema or what guards it.

import (
	"crypto/sha256"
	"database/sql"
	"encoding/hex"
	"errors"
	"strings"
	"testing"

	_ "github.com/jackc/pgx/v5/stdlib"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/pgtest"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registry"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registrytest"
)

func TestThePortalLoginRunsTheRegistry(t *testing.T) {
	dsn := registrytest.DSN(t)
	r, err := registry.Open(registrytest.AsPortal(t, dsn))
	if err != nil {
		t.Fatalf("the portal login opening the registry: %v", err)
	}
	defer func() { _ = r.Close() }()
	if err := r.SetSite(t.Context(), ""); err != nil {
		t.Fatalf("the portal login recording its site: %v", err)
	}
	if _, err := r.InitializeSlotPool(t.Context(), "galaxy-test", 2); err != nil {
		t.Fatalf("the portal login filling the slot pool: %v", err)
	}
	if _, err := r.AllocateSlot(t.Context(), "person-a"); err != nil {
		t.Fatalf("the portal login claiming a slot: %v", err)
	}
	// The start fills make a temporary table at a portal with no site.
	if _, err := r.RunStartFills(t.Context()); err != nil {
		t.Fatalf("the portal login running the start fills: %v", err)
	}
}

func TestThePortalLoginCannotChangeTheSchema(t *testing.T) {
	dsn := registrytest.DSN(t)
	db, err := sql.Open("pgx", registrytest.AsPortal(t, dsn))
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = db.Close() }()
	for _, s := range []string{
		`ALTER TABLE slot_ranges DISABLE TRIGGER slot_ranges_hub_only`,
		`ALTER TABLE slot_ranges DISABLE TRIGGER ALL`,
		`DROP TRIGGER slot_ranges_hub_only ON slot_ranges`,
		`CREATE OR REPLACE FUNCTION portal_hub_site() RETURNS text LANGUAGE sql AS $$ SELECT 'site_b' $$`,
		`DROP FUNCTION portal_hub_site()`,
		`DROP FUNCTION portal_slot_ranges_hub_only() CASCADE`,
		`ALTER FUNCTION portal_hub_site() OWNER TO CURRENT_USER`,
		`CREATE TABLE portal_shadow (x int)`,
		`CREATE FUNCTION portal_shadow() RETURNS int LANGUAGE sql AS $$ SELECT 1 $$`,
		`CREATE SCHEMA portal_shadow`,
		`ALTER TABLE slots ADD COLUMN portal_shadow int`,
		`ALTER TABLE slot_ranges OWNER TO CURRENT_USER`,
		`DROP TABLE slot_ranges`,
		`TRUNCATE slot_ranges`,
		`INSERT INTO schema_migrations (version, applied_at) VALUES (999, 0)`,
		`DELETE FROM schema_migrations`,
		`SET ROLE ` + registrytest.Owner,
		`ALTER DATABASE CURRENT OWNER TO CURRENT_USER`,
	} {
		if _, err := db.ExecContext(t.Context(), s); err == nil {
			t.Errorf("the portal login ran %q", s)
		}
	}
}

// What the portal login holds, read from the catalogs: anything beyond DML
// and SELECT on its tables, USAGE on sequences and EXECUTE on functions that
// are not trigger functions fails the test.
func TestThePortalLoginHoldsOnlyItsGrants(t *testing.T) {
	dsn := registrytest.DSN(t)
	registrytest.AsPortal(t, dsn)
	admin, err := sql.Open("pgx", dsn)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = admin.Close() }()
	l := registrytest.Login
	extra := func(what, query string) {
		t.Helper()
		rows, err := admin.QueryContext(t.Context(), query, l)
		if err != nil {
			t.Fatalf("%s: %v", what, err)
		}
		defer func() { _ = rows.Close() }()
		for rows.Next() {
			var s string
			if err := rows.Scan(&s); err != nil {
				t.Fatal(err)
			}
			t.Errorf("%s: %s", what, s)
		}
		if err := rows.Err(); err != nil {
			t.Fatal(err)
		}
	}
	extra("database privilege beyond CONNECT and TEMPORARY", `
		SELECT p FROM unnest(ARRAY['CREATE']) p
		 WHERE has_database_privilege($1, current_database(), p)`)
	extra("a function that runs with its owner's rights", `
		SELECT proname::text FROM pg_proc
		 WHERE pronamespace = 'public'::regnamespace AND prosecdef AND $1::text IS NOT NULL`)
	extra("CREATE on a schema", `
		SELECT nspname FROM pg_namespace WHERE has_schema_privilege($1, oid, 'CREATE')`)
	extra("owns an object", `
		SELECT c.relname FROM pg_class c WHERE c.relowner = $1::regrole
		UNION ALL SELECT p.proname FROM pg_proc p WHERE p.proowner = $1::regrole
		UNION ALL SELECT n.nspname FROM pg_namespace n WHERE n.nspowner = $1::regrole
		UNION ALL SELECT datname FROM pg_database WHERE datdba = $1::regrole AND datname = current_database()`)
	extra("member of a role", `
		SELECT roleid::regrole::text FROM pg_auth_members WHERE member = $1::regrole`)
	extra("a role is a member of the owner", `
		SELECT member::regrole::text FROM pg_auth_members WHERE roleid = '`+registrytest.Owner+`'::regrole AND $1::text IS NOT NULL`)
	// Grants to the login or to PUBLIC on the registry's own objects.
	extra("table privilege beyond DML", `
		SELECT c.relname || ' ' || a.privilege_type
		  FROM pg_class c, aclexplode(c.relacl) a
		 WHERE c.relnamespace = 'public'::regnamespace AND c.relkind IN ('r','p','v','m')
		   AND (a.grantee = 0 OR a.grantee = $1::regrole)
		   AND (a.privilege_type NOT IN ('SELECT','INSERT','UPDATE','DELETE')
		        OR (c.relname = 'schema_migrations' AND a.privilege_type <> 'SELECT')
		        OR a.grantee = 0)`)
	extra("sequence privilege beyond USAGE", `
		SELECT c.relname || ' ' || a.privilege_type
		  FROM pg_class c, aclexplode(c.relacl) a
		 WHERE c.relnamespace = 'public'::regnamespace AND c.relkind = 'S'
		   AND (a.grantee = 0 OR a.grantee = $1::regrole)
		   AND (a.privilege_type <> 'USAGE' OR a.grantee = 0)`)
	extra("EXECUTE on a trigger function, or to PUBLIC", `
		SELECT p.proname FROM pg_proc p, aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) a
		 WHERE p.pronamespace = 'public'::regnamespace
		   AND (a.grantee = 0 OR (a.grantee = $1::regrole AND p.prorettype = 'trigger'::regtype))`)
	extra("a table the login cannot use", `
		SELECT c.relname FROM pg_class c
		 WHERE c.relnamespace = 'public'::regnamespace AND c.relkind = 'r'
		   AND c.relname NOT IN ('`+strings.Join(registry.ApplyOnlyTables, "','")+`')
		   AND NOT has_table_privilege($1, c.oid, 'SELECT')`)
	extra("a grant on a table only Spock's apply and a re-seed write", `
		SELECT c.relname || ' ' || a.privilege_type
		  FROM pg_class c, aclexplode(c.relacl) a
		 WHERE c.relnamespace = 'public'::regnamespace
		   AND c.relname IN ('`+strings.Join(registry.ApplyOnlyTables, "','")+`')
		   AND (a.grantee = 0 OR a.grantee = $1::regrole)`)
}

func TestOpenRefusesASchemaBehindTheBuild(t *testing.T) {
	last := registry.Migrations[len(registry.Migrations)-1].Version
	behind, err := registry.InstallScriptThrough(registrytest.Owner, registrytest.Login, last-1)
	if err != nil {
		t.Fatal(err)
	}
	registrytest.DSN(t) // the roles exist on the server
	sum := sha256.Sum256([]byte(behind))
	dsn := pgtest.TemplateDSN(t, "registry-behind-"+hex.EncodeToString(sum[:8]), func(d string) error {
		db, err := sql.Open("pgx", d)
		if err != nil {
			return err
		}
		defer func() { _ = db.Close() }()
		_, err = db.Exec(behind)
		return err
	})
	r, err := registry.Open(dsn)
	if err == nil {
		_ = r.Close()
		t.Fatal("Open accepted a schema one version behind")
	}
	if !errors.Is(err, registry.ErrSchemaBehind) || !strings.Contains(err.Error(), "goat-zenoh-portal-store") {
		t.Fatalf("Open on a schema behind: %v, want ErrSchemaBehind naming goat-zenoh-portal-store", err)
	}
	// The installer brings it forward, and the portal's login opens it.
	r, err = registry.Open(registrytest.AsPortal(t, dsn))
	if err != nil {
		t.Fatalf("after the installer ran again: %v", err)
	}
	_ = r.Close()
}

func TestTheInstallScriptRunsAgainUnchanged(t *testing.T) {
	dsn := registrytest.DSN(t)
	admin, err := sql.Open("pgx", dsn)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = admin.Close() }()
	snapshot := func() string {
		var s string
		if err := admin.QueryRowContext(t.Context(), `
			SELECT string_agg(x, ';' ORDER BY x) FROM (
			  SELECT 'v' || version AS x FROM schema_migrations
			  UNION ALL SELECT c.relname || ':' || c.relowner::regrole || ':' || coalesce(c.relacl::text, '')
			    FROM pg_class c WHERE c.relnamespace = 'public'::regnamespace
			  UNION ALL SELECT p.oid::regprocedure::text || ':' || coalesce(p.proacl::text, '')
			    FROM pg_proc p WHERE p.pronamespace = 'public'::regnamespace) s`).Scan(&s); err != nil {
			t.Fatal(err)
		}
		return s
	}
	registrytest.AsPortal(t, dsn)
	first := snapshot()
	registrytest.AsPortal(t, dsn)
	if second := snapshot(); second != first {
		t.Fatal("a second run of the install script changed the schema, its owners or its grants")
	}
}

func TestInstallScriptRefusesTheLoginAsOwner(t *testing.T) {
	if _, err := registry.InstallScript("portal", "portal"); err == nil {
		t.Fatal("an install script whose owner is the portal login")
	}
}
