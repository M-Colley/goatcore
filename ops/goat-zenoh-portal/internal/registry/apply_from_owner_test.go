package registry_test

// Schema version 22, the check at Spock's apply (design
// island-mode-multi-writer.md §5.2). What it does inside Spock's apply is run
// by the partition harness (portal-c2-enrolment-arrives-from-non-owner,
// portal-c2-restamp-arrives-from-non-hub); these cases cover what holds in one
// database: who may touch its tables and readers, and how it decides trust.

import (
	"database/sql"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registrytest"
)

// The portal's login can neither read nor write the re-seed's copy markers or
// the log of refused changes.
func TestThePortalLoginHasNothingOnTheApplyTables(t *testing.T) {
	ldsn := registrytest.AsPortal(t, registrytest.DSN(t))
	db, err := sql.Open("pgx", ldsn)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = db.Close() }()
	for _, q := range []string{
		`SELECT count(*) FROM public.goat_reseed_copy`,
		`INSERT INTO public.goat_reseed_copy (sub_name, copy_user) VALUES ('s', 'u')`,
		`SELECT count(*) FROM portal_apply_refused`,
		`INSERT INTO portal_apply_refused (tbl, key, op, sender, reason, received) VALUES ('slots', 'k', 'UPDATE', 'n', 'unknown', '{}')`,
		`DELETE FROM portal_apply_refused`,
	} {
		if _, err := db.ExecContext(t.Context(), q); err == nil {
			t.Errorf("the portal's login ran %q", q)
		}
	}
}

// The sending-node readers run as the installer and no other role calls them,
// the portal's login included.
func TestThePortalLoginCannotCallTheSendingNodeReaders(t *testing.T) {
	dsn := registrytest.DSN(t)
	portal, pdsn := newLogin(t, dsn, false)
	registrytest.InstallHub(t, dsn, "site_a", "", portal)
	db, err := sql.Open("pgx", pdsn)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = db.Close() }()
	for _, q := range []string{`SELECT goat_installer.sending_node()`, `SELECT goat_installer.forwards_origins()`} {
		if _, err := db.ExecContext(t.Context(), q); err == nil {
			t.Errorf("the portal's login ran %q", q)
		}
	}
}

func distrust(t *testing.T, db *sql.DB, sender string) string {
	t.Helper()
	var r sql.NullString
	if err := db.QueryRowContext(t.Context(), `SELECT portal_apply_distrust($1)`, sender).Scan(&r); err != nil {
		t.Fatal(err)
	}
	if !r.Valid {
		return "trusted"
	}
	return r.String
}

// Without the installer's readers nothing that arrives is trusted; with them,
// a named sender is, and an unknown one is not.
func TestApplyTrustNeedsTheInstallersReaders(t *testing.T) {
	dsn := registrytest.DSN(t)
	db, err := sql.Open("pgx", dsn)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = db.Close() }()
	if got := distrust(t, db, "site_a"); got != "unknown" {
		t.Errorf("no installer readers: %q, want unknown", got)
	}
	registrytest.InstallHub(t, dsn, "site_a", "", registrytest.Login)
	// The installer records the hub but no name for this site: portal_site()
	// refuses, and apply reads no site and trusts no sender, without raising.
	var site sql.NullString
	if err := db.QueryRowContext(t.Context(), `SELECT portal_apply_site()`).Scan(&site); err != nil || site.Valid {
		t.Errorf("hub recorded, no site: portal_apply_site() = %v, %v; want NULL, no error", site, err)
	}
	if got := distrust(t, db, "site_a"); got != "unknown" {
		t.Errorf("hub recorded, no site, sender site_a: %q, want unknown", got)
	}
	registrytest.InstallSite(t, dsn, "site_b", registrytest.Login)
	if got := distrust(t, db, "site_a"); got != "trusted" {
		t.Errorf("installer readers, sender site_a: %q, want trusted", got)
	}
	if got := distrust(t, db, "unknown"); got != "unknown" {
		t.Errorf("installer readers, sender unknown: %q, want unknown", got)
	}
}

// A node is a site only by equality: the site's name, or <site>_<database>.
func TestANodeIsASiteOnlyByItsExactName(t *testing.T) {
	db, err := sql.Open("pgx", registrytest.DSN(t))
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = db.Close() }()
	var dbname string
	if err := db.QueryRowContext(t.Context(), `SELECT current_database()`).Scan(&dbname); err != nil {
		t.Fatal(err)
	}
	for _, c := range []struct {
		node, site string
		want       bool
	}{
		{"site_a", "site_a", true},
		{"site_a_" + dbname, "site_a", true},
		{"site_a_other", "site_a", false},
		{"site_ab", "site_a", false},
		{"site_a", "", false},
		{"unknown", "site_a", false},
	} {
		var got bool
		if err := db.QueryRowContext(t.Context(), `SELECT portal_node_is_site($1, nullif($2, ''))`, c.node, c.site).Scan(&got); err != nil {
			t.Fatal(err)
		}
		if got != c.want {
			t.Errorf("portal_node_is_site(%q, %q) = %v, want %v", c.node, c.site, got, c.want)
		}
	}
}
