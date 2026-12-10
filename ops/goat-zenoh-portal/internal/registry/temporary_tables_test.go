package registry_test

// Schema version 18: the portal's login may make temporary tables, and every
// registry function still reads the registry's own tables.

import (
	"database/sql"
	"strings"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registrytest"
)

// A login at a site that is not the hub makes a temporary portal_site naming
// no site; the hub-only and own-row refusals still see the site the registry
// records, and refuse.
func TestATemporaryTableDoesNotChangeWhatTheRegistryReads(t *testing.T) {
	dsn := registrytest.DSN(t)
	ldsn := registrytest.AsPortal(t, dsn)
	registrytest.InstallHub(t, dsn, "site_a", "", registrytest.Login)
	registrytest.InstallSite(t, dsn, "site_b", registrytest.Login)
	admin, err := sql.Open("pgx", dsn)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = admin.Close() }()
	if _, err := admin.ExecContext(t.Context(), `INSERT INTO portal_site (site, hub) VALUES ('site_b', 'site_a')
		ON CONFLICT (singleton) DO UPDATE SET site = EXCLUDED.site, hub = EXCLUDED.hub`); err != nil {
		t.Fatal(err)
	}
	db, err := sql.Open("pgx", ldsn)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = db.Close() }()
	conn, err := db.Conn(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = conn.Close() }()
	writes := []string{
		`INSERT INTO slot_ranges (site, lo, hi) VALUES ('site_b', 0, 10)`,
		`INSERT INTO portal_hub_views VALUES ('site_a', 'site_b', 1)`,
	}
	refused := func(when string) {
		t.Helper()
		for _, w := range writes {
			if _, err := conn.ExecContext(t.Context(), w); err == nil || !strings.Contains(err.Error(), "GP001") {
				t.Errorf("%s: %q: %v, want refused GP001", when, w, err)
			}
		}
	}
	refused("site_b")
	for _, s := range []string{
		`CREATE TEMP TABLE portal_site (singleton boolean, site text, set_at bigint, hub text)`,
		`INSERT INTO pg_temp.portal_site VALUES (true, '', 0, '')`,
	} {
		if _, err := conn.ExecContext(t.Context(), s); err != nil {
			t.Fatalf("the login making its temporary portal_site: %q: %v", s, err)
		}
	}
	var site string
	if err := conn.QueryRowContext(t.Context(), `SELECT portal_site()`).Scan(&site); err != nil || site != "site_b" {
		t.Errorf("portal_site() with a temporary portal_site: %q, %v; want site_b", site, err)
	}
	refused("site_b with a temporary portal_site")
}

// Every function in the registry's schema ends its search_path in pg_temp, as
// the installer requires after an install.
func TestEveryRegistryFunctionEndsItsSearchPathInPgTemp(t *testing.T) {
	db, err := sql.Open("pgx", registrytest.DSN(t))
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = db.Close() }()
	rows, err := db.QueryContext(t.Context(), `
		SELECT p.oid::regprocedure::text FROM pg_proc p
		 WHERE p.pronamespace = 'public'::regnamespace AND p.prokind IN ('f', 'p')
		   AND NOT EXISTS (SELECT 1 FROM unnest(coalesce(p.proconfig, '{}'::text[])) c
		                    WHERE c ~ '^search_path=.*pg_temp$')`)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = rows.Close() }()
	for rows.Next() {
		var f string
		if err := rows.Scan(&f); err != nil {
			t.Fatal(err)
		}
		t.Errorf("%s does not end its search_path in pg_temp", f)
	}
	if err := rows.Err(); err != nil {
		t.Fatal(err)
	}
}
