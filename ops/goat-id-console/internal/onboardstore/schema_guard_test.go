package onboardstore

import (
	"bytes"
	"errors"
	"log/slog"
	"strings"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/pgstore"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/pgtest"
)

// A database a later image migrated is at a schema version this binary has no
// migration for. Open refuses it, with or without a site, names both versions
// and the way back, and writes nothing.
func TestOpenRefusesANewerSchema(t *testing.T) {
	knownMax := pgstore.MaxVersion(Migrations)
	for _, tc := range []struct {
		name  string
		opts  []Option
		setup func(t *testing.T, dsn string)
	}{
		{"single-site, a store this binary migrated first", nil, func(t *testing.T, dsn string) {
			s, err := Open(dsn)
			if err != nil {
				t.Fatal(err)
			}
			_ = s.Close()
		}},
		{"with a site, a store this binary migrated first", []Option{WithSite(siteHub)}, func(t *testing.T, dsn string) {
			s, err := Open(dsn, WithSite(siteHub))
			if err != nil {
				t.Fatal(err)
			}
			_ = s.Close()
		}},
		{"a database holding only the newer version stamp", nil, func(*testing.T, string) {}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			dsn := pgtest.DSN(t)
			tc.setup(t, dsn)
			pgtest.StampSchemaVersion(t, dsn, knownMax+1)
			before := pgtest.Snapshot(t, dsn)

			s, err := Open(dsn, tc.opts...)
			if err == nil {
				_ = s.Close()
				t.Fatal("Open succeeded on a schema version above the highest this binary reads")
			}
			var tooNew *pgstore.SchemaTooNewError
			if !errors.As(err, &tooNew) {
				t.Fatalf("err = %v, want a *pgstore.SchemaTooNewError", err)
			}
			if tooNew.Have != knownMax+1 || tooNew.Max != knownMax || tooNew.Database == "" {
				t.Fatalf("error fields = %+v, want Have %d, Max %d and a database name", tooNew, knownMax+1, knownMax)
			}
			for _, want := range []string{"schema version 3", "reads up to version 2", "run an image that reads version 3", "restore the backup taken before the upgrade"} {
				if !strings.Contains(err.Error(), want) {
					t.Fatalf("error %q does not say %q", err, want)
				}
			}
			if after := pgtest.Snapshot(t, dsn); after != before {
				t.Fatalf("the refused Open changed the database:\nbefore:\n%s\nafter:\n%s", before, after)
			}
		})
	}
}

// A single-site console reads a database at the highest version this binary
// has, although it applies only version 1 itself.
func TestSingleSiteOpenAcceptsVersion2(t *testing.T) {
	dsn := pgtest.DSN(t)
	a := openAt(t, dsn, siteHub)
	if v := schemaVersion(t, a); v != 2 {
		t.Fatalf("schema version with a site = %d, want 2", v)
	}
	s, err := Open(dsn)
	if err != nil {
		t.Fatalf("single-site Open of a version 2 database: %v", err)
	}
	_ = s.Close()
}

// Open states in one log line what it did about schema version 2: applied it
// because a site is set, or left the store at version 1 because none is.
func TestOpenLogsWhatItDidAboutVersion2(t *testing.T) {
	var buf bytes.Buffer
	prev := slog.Default()
	slog.SetDefault(slog.New(slog.NewTextHandler(&buf, nil)))
	t.Cleanup(func() { slog.SetDefault(prev) })
	dsn := pgtest.DSN(t)

	open := func(opts ...Option) string {
		t.Helper()
		buf.Reset()
		s, err := Open(dsn, opts...)
		if err != nil {
			t.Fatal(err)
		}
		_ = s.Close()
		return buf.String()
	}
	if out := open(); !strings.Contains(out, "schema version 2 (owner_site) not applied: no site is set") {
		t.Fatalf("single-site Open on a version 1 store logged %q", out)
	}
	if out := open(WithSite(siteHub)); !strings.Contains(out, "applied schema version 2 (owner_site): this console has a site") || !strings.Contains(out, "site=site_a") {
		t.Fatalf("first Open with a site logged %q", out)
	}
	if out := open(WithSite(siteHub)); strings.Contains(out, "schema version 2") {
		t.Fatalf("second Open with a site logged a migration line: %q", out)
	}
	if out := open(); !strings.Contains(out, "the schema is at version 2 (owner_site) and no site is set") {
		t.Fatalf("single-site Open on a version 2 store logged %q", out)
	}
}
