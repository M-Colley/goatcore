package registry_test

// The site is the name the installer records at this site (installer/hub.sql,
// goat_installer.site; registry schema version 13): the portal's own row
// takes it, a write of another name to that row is not read, and a start
// with another GOAT_SITE is refused. Each site here is its own database, as
// in a deployment.

import (
	"context"
	"database/sql"
	"errors"
	"strings"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registry"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registrytest"
)

// openSite opens a registry whose installer records site as this site's name
// and site_a as the hub, with the site and the hub set as a start sets them.
func openSite(t *testing.T, site string) (*registry.Registry, string) {
	t.Helper()
	dsn := registrytest.DSN(t)
	registrytest.InstallHub(t, dsn, "site_a", testEpoch, "")
	registrytest.InstallSite(t, dsn, site, "")
	r, err := registry.Open(dsn)
	if err != nil {
		t.Fatalf("open: %v", err)
	}
	t.Cleanup(func() { _ = r.Close() })
	ctx := t.Context()
	registrytest.RecordSite(t, r.DB(), site)
	if err := r.SetSite(ctx, site); err != nil {
		t.Fatalf("SetSite(%s) at %s: %v", site, site, err)
	}
	if err := r.SetHub(ctx, "site_a"); err != nil {
		t.Fatal(err)
	}
	return r, dsn
}

func TestSiteIsTheInstallersName(t *testing.T) {
	ra, _ := openSite(t, "site_a")
	rb, _ := openSite(t, "site_b")
	ctx := t.Context()
	for _, c := range []struct {
		r    *registry.Registry
		want string
	}{{ra, "site_a"}, {rb, "site_b"}} {
		if got, err := c.r.Site(ctx); err != nil || got != c.want {
			t.Fatalf("Site() = %q, %v; want %q", got, err, c.want)
		}
	}
	if err := ra.SetSite(ctx, "site_b"); !errors.Is(err, registry.ErrSiteNotInstalled) {
		t.Fatalf("SetSite(site_b) where the installer records site_a: %v, want ErrSiteNotInstalled", err)
	}
	if _, err := ra.DB().ExecContext(ctx, `UPDATE portal_site SET site = 'site_b'`); err != nil {
		t.Fatalf("rename the site row: %v", err)
	}
	if got, err := ra.Site(ctx); err != nil || got != "site_a" {
		t.Fatalf("after the site row was renamed, Site() = %q, %v; want site_a", got, err)
	}
}

// A rename of the site row changes no owner check: at site_a, site_b's slot
// stays site_b's.
func TestSiteRenameChangesNoOwnerCheck(t *testing.T) {
	ra, dsn := openSite(t, "site_a")
	ctx := t.Context()
	if _, err := ra.InitializeSlotPool(ctx, "site-from-installer", 4); err != nil {
		t.Fatal(err)
	}
	if err := ra.ApplySlotRanges(ctx, mustRanges(t, "site_a:0-1,site_b:2-3"), "site_a", "site_a"); err != nil {
		t.Fatal(err)
	}
	var anchor string
	if err := ra.DB().GetContext(ctx, &anchor, `SELECT slot_id FROM slots WHERE idx = 2`); err != nil {
		t.Fatal(err)
	}
	// site_b holds the slot: its claim arrives as replication applies it.
	if _, err := ra.DB().ExecContext(ctx, `SET session_replication_role = replica;
		UPDATE slots SET assigned_to = 'sys-b', assigned_at = 1, assignment_id = 'asg-b' WHERE idx = 2;
		RESET session_replication_role`); err != nil {
		t.Fatal(err)
	}
	if _, err := ra.DB().ExecContext(ctx, `UPDATE portal_site SET site = 'site_b'`); err != nil {
		t.Fatalf("rename the site row: %v", err)
	}
	ownerChecks := func(t *testing.T, label string, q queryer) {
		t.Helper()
		if _, err := q.ExecContext(ctx, `UPDATE slots SET lifecycle_class = 'test' WHERE slot_id = $1`, anchor); !refusedHere(err) {
			t.Fatalf("%s: lifecycle of site_b's slot at site_a: %v, want the owner-site refusal", label, err)
		}
		if _, err := q.ExecContext(ctx, `SELECT portal_enrol_slot($1, 'cust-a', 'SENSOR', 'manual', 'unit-x', '')`, anchor); !refusedHere(err) {
			t.Fatalf("%s: site_a enrols a machine on site_b's slot: %v, want the owner-site refusal", label, err)
		}
		// The enrolment guard itself: a write holding the writers' mark reaches
		// it, and it reads the slot's owner against this site.
		func() {
			tx, err := q.BeginTx(ctx, nil)
			if err != nil {
				t.Fatal(err)
			}
			defer func() { _ = tx.Rollback() }()
			if _, err := tx.ExecContext(ctx, `SELECT goat_installer.enrolment_mark()`); err != nil {
				t.Fatal(err)
			}
			if _, err := tx.ExecContext(ctx, `UPDATE slots SET node_class = 'RAW' WHERE slot_id = $1`, anchor); !refusedHere(err) {
				t.Fatalf("%s: the enrolment guard takes a marked write of site_b's record at site_a: %v, want the owner-site refusal", label, err)
			}
		}()
		var claimable bool
		if err := q.QueryRowContext(ctx, `SELECT portal_slot_claimable(3)`).Scan(&claimable); err != nil || claimable {
			t.Fatalf("%s: idx 3 (site_b's range) claimable at site_a = %v, %v; want false", label, claimable, err)
		}
		if _, err := q.ExecContext(ctx, `UPDATE slots SET assigned_to = 'sys-a', assigned_at = 1, assignment_id = gen_random_uuid()::text WHERE idx = 3`); !refusedHere(err) {
			t.Fatalf("%s: site_a claims idx 3 in site_b's range: %v, want the refusal", label, err)
		}
	}
	ownerChecks(t, "after a rename of the site row", ra.DB())

	// Nor does a setting, at the session, the database or the role.
	var dbname string
	if err := ra.DB().GetContext(ctx, &dbname, `SELECT current_database()`); err != nil {
		t.Fatal(err)
	}
	for _, target := range []string{`DATABASE "` + dbname + `"`, `ROLE CURRENT_USER IN DATABASE "` + dbname + `"`} {
		if _, err := ra.DB().ExecContext(ctx, `ALTER `+target+` SET "portal.site" = 'site_b'`); err != nil {
			t.Fatal(err)
		}
		t.Cleanup(func() { _, _ = ra.DB().ExecContext(context.WithoutCancel(ctx), `ALTER `+target+` RESET ALL`) })
	}
	fresh, err := sql.Open("pgx", dsn)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = fresh.Close() }()
	conn, err := fresh.Conn(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = conn.Close() }()
	var seen, got string
	if err := conn.QueryRowContext(ctx, `SELECT current_setting('portal.site', true)`).Scan(&seen); err != nil || seen != "site_b" {
		t.Fatalf("the new session does not see the database and role setting: %q, %v", seen, err)
	}
	if _, err := conn.ExecContext(ctx, `SET portal.site = 'site_b'`); err != nil {
		t.Fatal(err)
	}
	if err := conn.QueryRowContext(ctx, `SELECT portal_site()`).Scan(&got); err != nil || got != "site_a" {
		t.Fatalf("portal_site() under settings = %q, %v; want site_a", got, err)
	}
	ownerChecks(t, "under session, database and role settings", conn)
}

// queryer is a *sql.Conn or the registry's pool.
type queryer interface {
	ExecContext(ctx context.Context, query string, args ...any) (sql.Result, error)
	QueryRowContext(ctx context.Context, query string, args ...any) *sql.Row
	BeginTx(ctx context.Context, opts *sql.TxOptions) (*sql.Tx, error)
}

// Where the installer records the goatnet's hub but no name for this site, the
// site is not read from the portal's own row: a start is refused, and so is
// every write that reads the site.
func TestSiteNotRecordedBesideAHubIsRefused(t *testing.T) {
	dsn := registrytest.DSN(t)
	registrytest.InstallHub(t, dsn, "site_a", testEpoch, "")
	r, err := registry.Open(dsn)
	if err != nil {
		t.Fatalf("open: %v", err)
	}
	t.Cleanup(func() { _ = r.Close() })
	ctx := t.Context()
	if err := r.SetSite(ctx, "site_b"); !errors.Is(err, registry.ErrSiteNotInstalled) {
		t.Fatalf("SetSite(site_b) where the installer records a hub and no site: %v, want ErrSiteNotInstalled", err)
	}
	if _, err := r.DB().ExecContext(ctx, `INSERT INTO portal_site (singleton, site, set_at) VALUES (true, 'site_b', 1)
		ON CONFLICT (singleton) DO UPDATE SET site = EXCLUDED.site`); err != nil {
		t.Fatal(err)
	}
	if got, err := r.Site(ctx); err == nil {
		t.Fatalf("Site() with no installer record beside a hub = %q, want an error", got)
	}
	if _, err := r.DB().ExecContext(ctx, `INSERT INTO slots (slot_id, idx) VALUES ('s-none', 0)`); err == nil {
		t.Fatal("a slot write with no installer site beside a hub was taken")
	}
}

// A site name reader the installer did not make is not read.
func TestSiteReaderNotTheInstallersIsNotRead(t *testing.T) {
	dsn := registrytest.DSN(t)
	r, err := registry.Open(dsn)
	if err != nil {
		t.Fatalf("open: %v", err)
	}
	t.Cleanup(func() { _ = r.Close() })
	ctx := t.Context()
	atSite(t, r, "site_a")
	role := "sr_" + strings.ReplaceAll(strings.ToLower(t.Name()), "/", "_")
	var dbname string
	if err := r.DB().GetContext(ctx, &dbname, `SELECT current_database()`); err != nil {
		t.Fatal(err)
	}
	if _, err := r.DB().ExecContext(ctx, `CREATE ROLE "`+role+`" NOLOGIN; GRANT CREATE ON DATABASE "`+dbname+`" TO "`+role+`"`); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		_, _ = r.DB().ExecContext(context.WithoutCancel(ctx), `DROP SCHEMA IF EXISTS goat_installer CASCADE; DROP OWNED BY "`+role+`"; DROP ROLE IF EXISTS "`+role+`"`)
	})
	conn, err := r.DB().Conn(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = conn.Close() }()
	if _, err := conn.ExecContext(ctx, `SET ROLE "`+role+`";
		CREATE SCHEMA goat_installer;
		CREATE FUNCTION goat_installer.site_name() RETURNS text LANGUAGE sql SECURITY DEFINER AS $f$ SELECT 'site_b' $f$;
		RESET ROLE`); err != nil {
		t.Fatal(err)
	}
	if got, err := r.Site(ctx); err != nil || got != "site_a" {
		t.Fatalf("Site() with a site_name() another role made = %q, %v; want site_a", got, err)
	}
}

// A database where the installer records no hub keeps its own row, as before
// (a portal at one site).
func TestSiteWithNoInstallerRecordIsTheRow(t *testing.T) {
	dsn := registrytest.DSN(t)
	registrytest.InstallHub(t, dsn, "", "", "")
	r, err := registry.Open(dsn)
	if err != nil {
		t.Fatalf("open: %v", err)
	}
	t.Cleanup(func() { _ = r.Close() })
	ctx := t.Context()
	if err := r.SetSite(ctx, "site_b"); err != nil {
		t.Fatal(err)
	}
	if got, err := r.Site(ctx); err != nil || got != "site_b" {
		t.Fatalf("Site() = %q, %v; want site_b", got, err)
	}
}

// Where the installer records the hub, a start needs the installer's site
// name too: one from before registry version 13 (no site reader), or a site
// reader the installer did not make, is refused, and names the store role.
func TestSiteStartWithTheHubAndNoInstallerSiteReaderIsRefused(t *testing.T) {
	for _, c := range []struct{ name, change string }{
		{"no site reader", `DROP FUNCTION goat_installer.site_name()`},
		{"a site reader another role owns", `CREATE ROLE "{role}" NOLOGIN; ALTER FUNCTION goat_installer.site_name() OWNER TO "{role}"`},
	} {
		t.Run(c.name, func(t *testing.T) {
			dsn := registrytest.DSN(t)
			registrytest.InstallHub(t, dsn, "site_a", testEpoch, "")
			registrytest.InstallSite(t, dsn, "site_b", "")
			r, err := registry.Open(dsn)
			if err != nil {
				t.Fatalf("open: %v", err)
			}
			t.Cleanup(func() { _ = r.Close() })
			ctx := t.Context()
			role := "sr_older_installer_reader"
			t.Cleanup(func() {
				_, _ = r.DB().ExecContext(context.WithoutCancel(ctx), `DROP SCHEMA IF EXISTS goat_installer CASCADE; DROP ROLE IF EXISTS "`+role+`"`)
			})
			if _, err := r.DB().ExecContext(ctx, strings.ReplaceAll(c.change, "{role}", role)); err != nil {
				t.Fatal(err)
			}
			err = r.SetSite(ctx, "site_b")
			if !errors.Is(err, registry.ErrSiteNotInstalled) {
				t.Fatalf("SetSite(site_b) with the hub recorded and %s: %v, want ErrSiteNotInstalled", c.name, err)
			}
			if !strings.Contains(err.Error(), "goat-zenoh-portal-store") {
				t.Fatalf("the refusal does not name the store role: %v", err)
			}
		})
	}
}
