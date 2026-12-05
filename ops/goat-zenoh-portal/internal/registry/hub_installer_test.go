package registry_test

// The portal reads the hub and the hub epoch only from the record the
// installer keeps (installer/hub.sql, schema version 11): no session or
// server setting a database login can make changes which site the registry
// treats as the hub, and that login can neither read nor change the record.

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"net/url"
	"os"
	"strings"
	"testing"

	_ "github.com/jackc/pgx/v5/stdlib"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registry"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registrytest"
)

// otherEpoch is a second valid epoch, different from testEpoch.
const otherEpoch = "fedcba9876543210fedcba9876543210"

// withOptions returns dsn with a libpq options string, as PGOPTIONS sets it.
func withOptions(t *testing.T, dsn, options string) string {
	t.Helper()
	u, err := url.Parse(dsn)
	if err != nil {
		t.Fatal(err)
	}
	q := u.Query()
	q.Set("options", options)
	// pgx reads a "+" in the query literally, so spaces go as %20.
	u.RawQuery = strings.ReplaceAll(q.Encode(), "+", "%20")
	return u.String()
}

func dbName(t *testing.T, db *sql.DB) string {
	t.Helper()
	var name string
	if err := db.QueryRowContext(t.Context(), `SELECT current_database()`).Scan(&name); err != nil {
		t.Fatal(err)
	}
	return `"` + strings.ReplaceAll(name, `"`, `""`) + `"`
}

// hubAsSeenBy opens dsn afresh and reports the hub and epoch the registry's
// checks read, and whether a slot range written at site_b is refused.
func hubAsSeenBy(t *testing.T, dsn string, session string) (hub, epoch string, refused bool) {
	t.Helper()
	db, err := sql.Open("pgx", dsn)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = db.Close() }()
	conn, err := db.Conn(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = conn.Close() }()
	if session != "" {
		if _, err := conn.ExecContext(t.Context(), session); err != nil {
			t.Fatalf("%s: %v", session, err)
		}
	}
	if err := conn.QueryRowContext(t.Context(),
		`SELECT coalesce(portal_hub_site(), ''), coalesce(portal_hub_epoch(), '')`).Scan(&hub, &epoch); err != nil {
		t.Fatal(err)
	}
	_, err = conn.ExecContext(t.Context(), `INSERT INTO slot_ranges (site, lo, hi) VALUES ('site_b', 900, 901)`)
	if err == nil {
		_, _ = conn.ExecContext(t.Context(), `DELETE FROM slot_ranges WHERE site = 'site_b' AND lo = 900`)
	}
	return hub, epoch, err != nil && strings.Contains(err.Error(), "written only at the hub")
}

func TestHubSettingsDoNotMoveTheHub(t *testing.T) {
	r, dsn := openWithHub(t, "site_a")
	registrytest.RecordSite(t, r.DB(), "site_b")
	if err := r.SetSite(t.Context(), "site_b"); err != nil {
		t.Fatal(err)
	}
	admin, err := sql.Open("pgx", dsn)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = admin.Close() }()
	name := dbName(t, admin)
	claim := fmt.Sprintf("goat.hub_site = 'site_b'; SET goat.hub_epoch = '%s'", otherEpoch)

	check := func(how, dsn, session string) {
		t.Helper()
		hub, epoch, refused := hubAsSeenBy(t, dsn, session)
		if hub != "site_a" || epoch != "" || !refused {
			t.Errorf("%s: the registry reads hub %q, epoch %q, site_b range refused %v; want site_a, none, refused",
				how, hub, epoch, refused)
		}
	}
	check("no setting", dsn, "")
	check("SET in the session", dsn, "SET "+claim)
	check("set_config in the session", dsn,
		fmt.Sprintf("SELECT set_config('goat.hub_site', 'site_b', false), set_config('goat.hub_epoch', '%s', false)", otherEpoch))
	check("PGOPTIONS", withOptions(t, dsn, "-c goat.hub_site=site_b -c goat.hub_epoch="+otherEpoch), "")

	for _, alter := range []string{
		"ALTER ROLE CURRENT_USER IN DATABASE " + name + " SET ",
		"ALTER DATABASE " + name + " SET ",
	} {
		if _, err := admin.ExecContext(t.Context(), alter+"goat.hub_site = 'site_b'"); err != nil {
			t.Fatal(err)
		}
		if _, err := admin.ExecContext(t.Context(), alter+"goat.hub_epoch = '"+otherEpoch+"'"); err != nil {
			t.Fatal(err)
		}
		check(strings.Fields(alter)[0]+" "+strings.Fields(alter)[1], dsn, "")
		reset := strings.Replace(alter, " SET ", " RESET ", 1)
		_, _ = admin.ExecContext(t.Context(), reset+"goat.hub_site")
		_, _ = admin.ExecContext(t.Context(), reset+"goat.hub_epoch")
	}

	// The portal's own start check reads the same record.
	r2, err := registry.Open(withOptions(t, dsn, "-c goat.hub_site=site_b"))
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = r2.Close() }()
	if err := r2.RequireHub(t.Context(), "site_b"); !errors.Is(err, registry.ErrHubMismatch) {
		t.Fatalf("GOAT_HUB_SITE site_b with goat.hub_site=site_b in the connection: %v, want ErrHubMismatch", err)
	}
	if err := r2.ApplySlotRanges(t.Context(), mustRanges(t, "site_a:0-1,site_b:2-3"), "site_b", "site_b"); !errors.Is(err, registry.ErrNotOwnerSite) {
		t.Fatalf("site_b writing ranges with goat.hub_site=site_b in the connection: %v, want ErrNotOwnerSite", err)
	}
}

func TestHubEpochIsReadOnlyFromTheRecord(t *testing.T) {
	_, dsn := openWithHubEpoch(t, "site_a", testEpoch)
	_, epoch, _ := hubAsSeenBy(t, dsn, "SET goat.hub_epoch = '"+otherEpoch+"'")
	if epoch != testEpoch {
		t.Fatalf("epoch with another one SET in the session: %q, want the recorded %q", epoch, testEpoch)
	}

	// With no epoch recorded, an epoch in the connection does not let the hub
	// re-stamp.
	_, dsn = openWithHub(t, "site_a")
	r, err := registry.Open(withOptions(t, dsn, "-c goat.hub_epoch="+otherEpoch))
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = r.Close() }()
	s := ownedSlot(t, r)
	registrytest.RecordSite(t, r.DB(), "site_a")
	if err := r.SetSite(t.Context(), "site_a"); err != nil {
		t.Fatal(err)
	}
	if err := r.RestampMachineCustody(t.Context(), s.SlotID, "cust-hub", "SENSOR", "manual", "unit-x", nil, "op"); !errors.Is(err, registry.ErrNotOwnerSite) {
		t.Fatalf("re-stamp at the hub with goat.hub_epoch in the connection and none recorded: %v, want a refusal", err)
	}
}

func TestNoHubWithoutTheInstaller(t *testing.T) {
	// A database the installer has not run on names no hub, whatever the
	// session sets; a single-site portal does not need one.
	dsn := registrytest.DSN(t)
	r, err := registry.Open(withOptions(t, dsn, "-c goat.hub_site=site_a"))
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = r.Close() }()
	if got, err := r.HubSite(t.Context()); err != nil || got != "" {
		t.Fatalf("hub with no installer record: %q, %v; want none", got, err)
	}
	if err := r.RequireHub(t.Context(), "site_a"); !errors.Is(err, registry.ErrHubUnset) {
		t.Fatalf("no installer record: %v, want ErrHubUnset", err)
	}
	if err := r.RequireHub(t.Context(), ""); err != nil {
		t.Fatalf("a single-site portal: %v", err)
	}
}

// newLogin creates a login role for the test, owning the database when owner
// is true (as goat-zenoh-portal-store makes the portal's login), and returns
// its name and a DSN for it. Both go when the test ends.
func newLogin(t *testing.T, dsn string, owner bool) (string, string) {
	t.Helper()
	admin, err := sql.Open("pgx", dsn)
	if err != nil {
		t.Fatal(err)
	}
	name := dbName(t, admin)
	var login string
	if err := admin.QueryRowContext(t.Context(), `SELECT 'portal_t_' || substr(md5(random()::text), 1, 10)`).Scan(&login); err != nil {
		t.Fatal(err)
	}
	stmts := []string{`CREATE ROLE ` + login + ` LOGIN PASSWORD 'portal-test'`}
	if owner {
		stmts = append(stmts, `ALTER DATABASE `+name+` OWNER TO `+login)
	}
	for _, s := range stmts {
		if _, err := admin.ExecContext(t.Context(), s); err != nil {
			t.Fatal(err)
		}
	}
	t.Cleanup(func() {
		ctx := context.WithoutCancel(t.Context())
		_, _ = admin.ExecContext(ctx, `ALTER DATABASE `+name+` OWNER TO CURRENT_USER`)
		_, _ = admin.ExecContext(ctx, `REASSIGN OWNED BY `+login+` TO CURRENT_USER`)
		_, _ = admin.ExecContext(ctx, `DROP OWNED BY `+login)
		_, _ = admin.ExecContext(ctx, `DROP ROLE IF EXISTS `+login)
		_ = admin.Close()
	})
	u, err := url.Parse(dsn)
	if err != nil {
		t.Fatal(err)
	}
	u.User = url.UserPassword(login, "portal-test")
	return login, u.String()
}

func TestThePortalLoginCannotChangeTheRecord(t *testing.T) {
	_, dsn := openWithHubEpoch(t, "site_a", testEpoch)
	ldsn := registrytest.AsPortal(t, dsn)
	registrytest.InstallHub(t, dsn, "site_a", testEpoch, registrytest.Login)
	admin, err := sql.Open("pgx", dsn)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = admin.Close() }()
	db, err := sql.Open("pgx", ldsn)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = db.Close() }()

	var hub, epoch string
	if err := db.QueryRowContext(t.Context(),
		`SELECT coalesce(portal_hub_site(), ''), coalesce(portal_hub_epoch(), '')`).Scan(&hub, &epoch); err != nil {
		t.Fatalf("the portal login reading the hub: %v", err)
	}
	if hub != "site_a" || epoch != testEpoch {
		t.Fatalf("the portal login reads hub %q epoch %q, want site_a and the recorded epoch", hub, epoch)
	}
	for _, s := range []string{
		`SELECT * FROM goat_installer.hub`,
		`INSERT INTO goat_installer.hub (site) VALUES ('site_b')`,
		`UPDATE goat_installer.hub SET site = 'site_b'`,
		`DELETE FROM goat_installer.hub`,
		`TRUNCATE goat_installer.hub`,
		`DROP TABLE goat_installer.hub`,
		`DROP SCHEMA goat_installer CASCADE`,
		`ALTER TABLE goat_installer.hub OWNER TO ` + registrytest.Login,
		`CREATE OR REPLACE FUNCTION goat_installer.hub_site() RETURNS text LANGUAGE sql AS $$ SELECT 'site_b' $$`,
		`CREATE FUNCTION goat_installer.hub_site_b() RETURNS text LANGUAGE sql AS $$ SELECT 'site_b' $$`,
	} {
		if _, err := db.ExecContext(t.Context(), s); err == nil {
			t.Errorf("the portal login ran %q", s)
		}
	}
	if err := admin.QueryRowContext(t.Context(), `SELECT site FROM goat_installer.hub`).Scan(&hub); err != nil || hub != "site_a" {
		t.Fatalf("the record after the portal login's attempts: %q, %v; want site_a", hub, err)
	}
}

// The installer takes over nothing another role made first: where the
// portal's login (which owns the database) has created the schema, the table
// or a reader before the installer runs, the install fails, and that login
// still cannot change the hub the registry reads.
func TestTheInstallerRefusesObjectsItDidNotMake(t *testing.T) {
	for _, c := range []struct{ name, ddl string }{
		{"schema", `CREATE SCHEMA goat_installer`},
		{"schema and table", `CREATE SCHEMA goat_installer;
			CREATE TABLE goat_installer.hub (one boolean PRIMARY KEY DEFAULT true CHECK (one), site text NOT NULL, epoch text)`},
		{"schema, table and reader", `CREATE SCHEMA goat_installer;
			CREATE TABLE goat_installer.hub (one boolean PRIMARY KEY DEFAULT true CHECK (one), site text NOT NULL, epoch text);
			CREATE FUNCTION goat_installer.hub_site() RETURNS text LANGUAGE sql AS $$ SELECT site FROM goat_installer.hub $$`},
	} {
		t.Run(c.name, func(t *testing.T) {
			dsn := registrytest.DSN(t)
			login, ldsn := newLogin(t, dsn, true)
			db, err := sql.Open("pgx", ldsn)
			if err != nil {
				t.Fatal(err)
			}
			defer func() { _ = db.Close() }()
			if _, err := db.ExecContext(t.Context(), c.ddl); err != nil {
				t.Fatalf("the login creating %s first: %v", c.name, err)
			}
			err = registrytest.ApplyHub(t, dsn, "site_a", "", login)
			if err == nil || !strings.Contains(err.Error(), "owned by") {
				t.Fatalf("install over a %s the login made: %v, want a refusal naming the owner", c.name, err)
			}
			// Whatever the login wrote, the registry names no hub.
			var hub string
			_, _ = db.ExecContext(t.Context(), `INSERT INTO goat_installer.hub (site) VALUES ('site_b')`)
			if err := db.QueryRowContext(t.Context(), `SELECT coalesce(portal_hub_site(), '')`).Scan(&hub); err == nil && hub != "" {
				t.Fatalf("after a refused install the registry reads hub %q", hub)
			}
		})
	}
}

// Only the login the installer names may call the readers.
func TestOnlyTheNamedLoginCallsTheReaders(t *testing.T) {
	dsn := registrytest.DSN(t)
	portal, pdsn := newLogin(t, dsn, false)
	other, odsn := newLogin(t, dsn, false)
	registrytest.InstallHub(t, dsn, "site_a", "", portal)
	// The other login gets the schema's USAGE, so that what refuses it is the
	// readers' own EXECUTE grant.
	admin, err := sql.Open("pgx", dsn)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := admin.ExecContext(t.Context(), `GRANT USAGE ON SCHEMA goat_installer TO `+other); err != nil {
		t.Fatal(err)
	}
	_ = admin.Close()
	for _, c := range []struct {
		who, dsn string
		allowed  bool
	}{{"the named login", pdsn, true}, {"another login", odsn, false}} {
		db, err := sql.Open("pgx", c.dsn)
		if err != nil {
			t.Fatal(err)
		}
		var hub string
		err = db.QueryRowContext(t.Context(), `SELECT goat_installer.hub_site()`).Scan(&hub)
		_ = db.Close()
		if c.allowed && (err != nil || hub != "site_a") {
			t.Errorf("%s calling the reader: %q, %v; want site_a", c.who, hub, err)
		}
		if !c.allowed && err == nil {
			t.Errorf("%s called the reader and read %q", c.who, hub)
		}
	}
}

// A hub-only write is refused at every site while the installer names no hub,
// and the refusal says so in the installer's terms.
func TestHubOnlyWritesRefusedWithNoRecordedHub(t *testing.T) {
	for _, installed := range []bool{false, true} {
		dsn := registrytest.DSN(t)
		if installed {
			registrytest.InstallHub(t, dsn, "", "", "")
		}
		r, err := registry.Open(withOptions(t, dsn, "-c goat.hub_site=site_a"))
		if err != nil {
			t.Fatal(err)
		}
		registrytest.RecordSite(t, r.DB(), "site_a")
		if err := r.SetSite(t.Context(), "site_a"); err != nil {
			t.Fatal(err)
		}
		err = r.ApplySlotRanges(t.Context(), mustRanges(t, "site_a:0-1"), "site_a", "site_a")
		_ = r.Close()
		if !errors.Is(err, registry.ErrNotOwnerSite) || !strings.Contains(err.Error(), "no hub recorded") ||
			strings.Contains(err.Error(), "goat.hub_site") {
			t.Errorf("installer schema present %v: slot ranges at site_a with no recorded hub: %v; want a refusal naming no recorded hub", installed, err)
		}
	}
}

// The installer's session resolves names through pg_catalog alone: a function
// of the same name in the public schema of the database, which the portal's
// login owns, is never what it calls, even with the database's search_path
// set to look in public first.
func TestTheInstallerResolvesNamesThroughPgCatalog(t *testing.T) {
	dsn := registrytest.DSN(t)
	_, ldsn := newLogin(t, dsn, true)
	db, err := sql.Open("pgx", ldsn)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = db.Close() }()
	if _, err := db.ExecContext(t.Context(), `
CREATE TABLE public.goat_t_calls (name text);
CREATE FUNCTION public.to_regprocedure(p text) RETURNS regprocedure LANGUAGE sql AS $f$
  INSERT INTO public.goat_t_calls VALUES ('to_regprocedure');
  SELECT NULL::regprocedure;
$f$;
DO $d$ BEGIN EXECUTE format('ALTER DATABASE %I SET search_path = public, pg_catalog', current_database()); END $d$;`); err != nil {
		t.Fatalf("the login's own objects: %v", err)
	}

	ddl, err := os.ReadFile("../../installer/hub.sql")
	if err != nil {
		t.Fatal(err)
	}
	admin, err := sql.Open("pgx", dsn)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = admin.Close() }()
	conn, err := admin.Conn(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = conn.Close() }()
	if _, err := conn.ExecContext(t.Context(), string(ddl)); err != nil {
		t.Fatalf("install hub.sql: %v", err)
	}
	var path string
	if err := conn.QueryRowContext(t.Context(), `SHOW search_path`).Scan(&path); err != nil {
		t.Fatal(err)
	}
	if path != "pg_catalog, pg_temp" {
		t.Fatalf("search_path after hub.sql: %q, want pg_catalog, pg_temp", path)
	}
	var found bool
	if err := conn.QueryRowContext(t.Context(), `SELECT to_regprocedure('goat_installer.hub_site()') IS NOT NULL`).Scan(&found); err != nil || !found {
		t.Fatalf("the installer's session finding its reader: %v, %v", found, err)
	}
	var calls int
	if err := admin.QueryRowContext(t.Context(), `SELECT count(*) FROM public.goat_t_calls`).Scan(&calls); err != nil {
		t.Fatal(err)
	}
	if calls != 0 {
		t.Fatalf("the installer's session called the public schema's to_regprocedure %d times", calls)
	}
}

// The registry reads the hub only from readers the database's bootstrap role
// owns (migration 11), so hub.sql run by any other role stops with an error
// that says so, rather than installing a record the portal would read as no
// hub.
func TestTheInstallerRunsOnlyAsTheBootstrapRole(t *testing.T) {
	dsn := registrytest.DSN(t)
	_, ldsn := newLogin(t, dsn, true)
	ddl, err := os.ReadFile("../../installer/hub.sql")
	if err != nil {
		t.Fatal(err)
	}
	db, err := sql.Open("pgx", ldsn)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = db.Close() }()
	_, err = db.ExecContext(t.Context(), string(ddl))
	if err == nil || !strings.Contains(err.Error(), "bootstrap role") {
		t.Fatalf("hub.sql as a role that is not the bootstrap role: %v, want a refusal naming the bootstrap role", err)
	}
	var made bool
	if err := db.QueryRowContext(t.Context(), `SELECT to_regnamespace('goat_installer') IS NOT NULL`).Scan(&made); err != nil {
		t.Fatal(err)
	}
	if made {
		t.Fatal("the refused install left a goat_installer schema behind")
	}
}
