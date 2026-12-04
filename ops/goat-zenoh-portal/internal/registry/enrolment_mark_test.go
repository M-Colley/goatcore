package registry_test

// The mark the enrolment writers hold for their one write is the installer's
// (installer/hub.sql: goat_installer.enrolment_mark(), enrolment_unmark() and
// enrolment_marked(), which run as a role the installer makes without login;
// registry schema version 13). Where the installer has made it, a temporary
// table of the marker's name marks nothing, and only the portal's login may
// take the mark.

import (
	"context"
	"database/sql"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registry"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registrytest"
)

// inTx runs each statement in one transaction and returns the first error.
func inTx(t *testing.T, r *registry.Registry, stmts ...string) error {
	t.Helper()
	ctx := t.Context()
	tx, err := r.DB().BeginTx(ctx, nil)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = tx.Rollback() }()
	for _, q := range stmts {
		if _, err := tx.ExecContext(ctx, q); err != nil {
			return err
		}
	}
	return nil
}

func TestEnrolmentMarkIsTheInstallers(t *testing.T) {
	r, _ := openWithHubEpoch(t, "site_a", testEpoch)
	ctx := t.Context()
	s := ownedSlot(t, r) // at site_b, which owns s
	if _, err := r.DB().ExecContext(ctx, `SELECT portal_enrol_slot($1, 'cust-owner', 'SERVICES', 'supervised', 'unit-x', '')`, s.SlotID); err != nil {
		t.Fatalf("the owner enrols through the writer: %v", err)
	}
	raw := `UPDATE slots SET node_class = 'RAW' WHERE slot_id = '` + s.SlotID + `'`

	if err := inTx(t, r, `CREATE TEMPORARY TABLE portal_enrolment_write (held boolean) ON COMMIT DROP`, raw); !refusedHere(err) {
		t.Fatalf("a raw write at the owner holding a temporary table of the marker's name: %v, want the refusal", err)
	}
	if err := inTx(t, r, `SELECT goat_installer.enrolment_mark()`, raw); err != nil {
		t.Fatalf("a raw write at the owner holding the installer's mark: %v", err)
	}
	if err := inTx(t, r, `SELECT goat_installer.enrolment_mark()`, `SELECT goat_installer.enrolment_unmark()`, raw); !refusedHere(err) {
		t.Fatalf("a raw write after the mark was given back: %v, want the refusal", err)
	}
	// A mark is for its own transaction: one taken and committed marks no later one.
	if _, err := r.DB().ExecContext(ctx, `SELECT goat_installer.enrolment_mark()`); err != nil {
		t.Fatal(err)
	}
	if _, err := r.DB().ExecContext(ctx, raw); !refusedHere(err) {
		t.Fatalf("a raw write after a mark committed in an earlier transaction: %v, want the refusal", err)
	}
	if got := slotColumn(t, r, s.SlotID, "node_class"); got != "SERVICES" {
		t.Fatalf("node_class = %q, want the writer's SERVICES", got)
	}
}

func TestEnrolmentMarkRunsAsANoLoginRole(t *testing.T) {
	r, _ := openWithHubEpoch(t, "site_a", testEpoch)
	ctx := t.Context()
	for _, f := range []string{"goat_installer.enrolment_mark()", "goat_installer.enrolment_unmark()", "goat_installer.enrolment_marked()"} {
		var definer, other bool
		if err := r.DB().QueryRowContext(ctx,
			`SELECT p.prosecdef, has_function_privilege('pg_monitor', p.oid, 'EXECUTE')
			   FROM pg_proc p WHERE p.oid = to_regprocedure($1)`, f).Scan(&definer, &other); err != nil {
			t.Fatalf("%s: %v", f, err)
		}
		if !definer || other {
			t.Fatalf("%s: security definer %v, callable by a role the installer did not name %v; want true, false", f, definer, other)
		}
	}
	var login, super, create, bypass, members bool
	if err := r.DB().QueryRowContext(ctx,
		`SELECT a.rolcanlogin, a.rolsuper, a.rolcreaterole OR a.rolcreatedb, a.rolbypassrls OR a.rolreplication,
		        EXISTS (SELECT 1 FROM pg_auth_members m WHERE m.roleid = a.oid)
		   FROM pg_roles a JOIN pg_proc p ON p.proowner = a.oid
		  WHERE p.oid = 'goat_installer.enrolment_mark()'::regprocedure`).Scan(&login, &super, &create, &bypass, &members); err != nil {
		t.Fatal(err)
	}
	if login || super || create || bypass || members {
		t.Fatalf("the mark's role: login %v, superuser %v, creates roles or databases %v, bypasses RLS or replicates %v, has members %v; want none",
			login, super, create, bypass, members)
	}
	var tableOpen bool
	if err := r.DB().QueryRowContext(ctx,
		`SELECT has_table_privilege('pg_monitor', 'goat_installer.enrolment_marks', 'SELECT,INSERT,UPDATE,DELETE')`).Scan(&tableOpen); err != nil {
		t.Fatal(err)
	}
	if tableOpen {
		t.Fatal("the marks table is open to a role the installer did not name")
	}
}

// An install puts the mark's role back to no login, no members and no
// memberships, whatever was done to it since.
func TestInstallerKeepsTheMarkRoleWithoutLogin(t *testing.T) {
	r, dsn := openWithHubEpoch(t, "site_a", testEpoch)
	ctx := t.Context()
	var role string
	if err := r.DB().GetContext(ctx, &role,
		`SELECT pg_get_userbyid(proowner) FROM pg_proc WHERE oid = 'goat_installer.enrolment_mark()'::regprocedure`); err != nil {
		t.Fatal(err)
	}
	q := `"` + role + `"`
	t.Cleanup(func() { registrytest.InstallHub(t, dsn, "site_a", testEpoch, "") })
	if _, err := r.DB().ExecContext(context.Background(), `ALTER ROLE `+q+` LOGIN; GRANT `+q+` TO pg_monitor; GRANT pg_read_all_stats TO `+q); err != nil {
		t.Fatal(err)
	}
	registrytest.InstallHub(t, dsn, "site_a", testEpoch, "")
	var login, members bool
	if err := r.DB().QueryRowContext(ctx,
		`SELECT rolcanlogin, EXISTS (SELECT 1 FROM pg_auth_members m WHERE m.roleid = a.oid OR m.member = a.oid) FROM pg_roles a WHERE rolname = $1`,
		role).Scan(&login, &members); err != nil {
		t.Fatal(err)
	}
	if login || members {
		t.Fatalf("after a reinstall the mark's role has login %v, members or memberships %v; want neither", login, members)
	}
}

// With no installer record, the temporary table is the mark, as in version 12.
func TestEnrolmentMarkWithNoInstallerIsTheTemporaryTable(t *testing.T) {
	r, err := registry.Open(registrytest.DSN(t))
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = r.Close() })
	check := `DO $$ BEGIN IF NOT portal_enrolment_marked() THEN RAISE EXCEPTION 'not marked'; END IF; END $$`
	if err := inTx(t, r, `SELECT portal_enrolment_write_begin()`, check); err != nil {
		t.Fatalf("the writers' mark with no installer: %v", err)
	}
	if err := inTx(t, r, check); err == nil {
		t.Fatal("marked with no mark taken")
	}
}

// A mark whose writers run as a role that can log in, or as a superuser, is
// not the installer's: the guard does not read it.
func TestEnrolmentMarkOwnedByALoginRoleIsNotRead(t *testing.T) {
	r, _ := openWithHubEpoch(t, "site_a", testEpoch)
	ctx := t.Context()
	var installed bool
	if err := r.DB().GetContext(ctx, &installed, `SELECT portal_enrolment_mark_is_installed()`); err != nil || !installed {
		t.Fatalf("the installer's mark is installed: %v, %v", installed, err)
	}
	if _, err := r.DB().ExecContext(ctx, `ALTER FUNCTION goat_installer.enrolment_mark() OWNER TO CURRENT_USER`); err != nil {
		t.Fatal(err)
	}
	if err := r.DB().GetContext(ctx, &installed, `SELECT portal_enrolment_mark_is_installed()`); err != nil || installed {
		t.Fatalf("with mark() owned by a superuser that can log in, installed = %v, %v; want false", installed, err)
	}
}

// The mark's role belongs to the whole server: installs into several of its
// databases at once all succeed.
func TestInstallsAtOnceInSeveralDatabases(t *testing.T) {
	dsns := make([]string, 6)
	for i := range dsns {
		dsns[i] = registrytest.DSN(t)
	}
	db, err := sql.Open("pgx", dsns[0])
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = db.Close() }()
	t.Cleanup(func() { registrytest.InstallHub(t, dsns[0], "site_a", testEpoch, "") })
	for round := 0; round < 6; round++ {
		if round%2 == 1 { // every other round, each install finds the role changed
			if _, err := db.ExecContext(t.Context(), `ALTER ROLE goat_installer_mark LOGIN; GRANT goat_installer_mark TO pg_monitor`); err != nil {
				t.Fatal(err)
			}
		}
		errs := make(chan error, len(dsns))
		for _, dsn := range dsns {
			go func(dsn string) { errs <- registrytest.ApplyHub(t, dsn, "site_a", testEpoch, "") }(dsn)
		}
		var failed []error
		for range dsns { // every install ends before the round is judged
			if err := <-errs; err != nil {
				failed = append(failed, err)
			}
		}
		if len(failed) > 0 {
			t.Fatalf("round %d: %d of %d installs failed, first: %v", round, len(failed), len(dsns), failed[0])
		}
		var login, members bool
		if err := db.QueryRowContext(t.Context(), `SELECT rolcanlogin, EXISTS (SELECT 1 FROM pg_auth_members m WHERE m.roleid = a.oid)
			FROM pg_roles a WHERE rolname = 'goat_installer_mark'`).Scan(&login, &members); err != nil || login || members {
			t.Fatalf("round %d: the mark's role after the installs: login %v, members %v, %v", round, login, members, err)
		}
	}
}
