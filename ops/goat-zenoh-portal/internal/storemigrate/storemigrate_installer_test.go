package storemigrate

import (
	"database/sql"
	"net/url"
	"path/filepath"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/pgtest"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registry"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registrytest"
)

// The cutover's import: goat-zenoh-portal-store installs schema version 1
// (install-sql --upto 1), store-migrate imports the SQLite rows as the portal's
// login, which cannot create a table, and the next install brings the schema
// to the build's version over the imported rows. The login then opens it.
func TestImportAsTheLoginIntoTheInstallersVersion1(t *testing.T) {
	ctx := t.Context()
	src := filepath.Join(t.TempDir(), "registry.db")
	writeSQLite(ctx, t, src, registryFixture...)
	// A database of its own (the installer owns a whole database), empty, with
	// the two roles.
	dsn := pgtest.TemplateDSN(t, "storemigrate-installer-empty", func(string) error { return nil })
	admin, err := sql.Open("pgx", dsn)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = admin.Close() }()
	if _, err := admin.ExecContext(ctx, `DO $r$ BEGIN
  BEGIN CREATE ROLE `+registrytest.Owner+` NOLOGIN; EXCEPTION WHEN duplicate_object OR unique_violation THEN NULL; END;
  BEGIN CREATE ROLE `+registrytest.Login+` LOGIN PASSWORD '`+registrytest.LoginPassword+`'; EXCEPTION WHEN duplicate_object OR unique_violation THEN NULL; END;
END $r$`); err != nil {
		t.Fatal(err)
	}
	v1, err := registry.InstallScriptUpTo(registrytest.Owner, registrytest.Login, 1)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := admin.ExecContext(ctx, v1); err != nil {
		t.Fatalf("install version 1: %v", err)
	}

	u, err := url.Parse(dsn)
	if err != nil {
		t.Fatal(err)
	}
	u.User = url.UserPassword(registrytest.Login, registrytest.LoginPassword)
	login := u.String()
	if _, _, err := Import(ctx, Registry, src, login); err != nil {
		t.Fatalf("import as the login: %v", err)
	}

	all, err := registry.InstallScript(registrytest.Owner, registrytest.Login)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := admin.ExecContext(ctx, all); err != nil {
		t.Fatalf("install the build's schema over the imported rows: %v", err)
	}
	r, err := registry.Open(login)
	if err != nil {
		t.Fatalf("open as the login: %v", err)
	}
	_ = r.Close()
	var topics int
	if err := admin.QueryRowContext(ctx, `SELECT count(*) FROM public.topics`).Scan(&topics); err != nil {
		t.Fatal(err)
	}
	if topics == 0 {
		t.Fatal("no topic rows after the import and the install")
	}
}
