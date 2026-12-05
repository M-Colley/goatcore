package onboardstore

import (
	"bytes"
	"context"
	"errors"
	"fmt"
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
			for _, want := range []string{
				fmt.Sprintf("schema version %d", knownMax+1),
				fmt.Sprintf("reads up to version %d", knownMax),
				fmt.Sprintf("run an image that reads version %d", knownMax+1),
				"restore the backup taken before the upgrade",
			} {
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
func TestSingleSiteOpenAcceptsTheHighestVersion(t *testing.T) {
	dsn := pgtest.DSN(t)
	a := openAt(t, dsn, siteHub)
	if v, want := schemaVersion(t, a), pgstore.MaxVersion(Migrations); v != want || want != 7 {
		t.Fatalf("schema version with a site = %d and the binary's highest is %d; want both 7", v, want)
	}
	s, err := Open(dsn)
	if err != nil {
		t.Fatalf("single-site Open of a version 7 database: %v", err)
	}
	_ = s.Close()
}

// A store that an earlier image with a site left at version 2 is brought to
// version 7 by a console with a site, and the log says which versions it applied.
func TestOpenWithASiteAppliesVersions3To7OnAVersion2Store(t *testing.T) {
	var buf bytes.Buffer
	prev := slog.Default()
	slog.SetDefault(slog.New(slog.NewTextHandler(&buf, nil)))
	t.Cleanup(func() { slog.SetDefault(prev) })
	dsn := pgtest.DSN(t)
	single, err := Open(dsn)
	if err != nil {
		t.Fatal(err)
	}
	// What version 2 alone leaves behind.
	if _, err := single.DB().ExecContext(context.Background(), ownerSiteSQL); err != nil {
		t.Fatal(err)
	}
	_ = single.Close()
	pgtest.StampSchemaVersion(t, dsn, 2)
	buf.Reset()
	a := openAt(t, dsn, siteHub)
	if v := schemaVersion(t, a); v != 7 {
		t.Fatalf("schema version = %d, want 7", v)
	}
	if out := buf.String(); !strings.Contains(out, "applied schema versions 3 to 7 (owner_site, value_collisions, goat_revocations, onboard_action_outcomes, local tables)") {
		t.Fatalf("log = %q, want the versions 3 to 7 line", out)
	}
}

// Open states in one log line what it did about the owner_site schema
// versions: applied them because a site is set, or left the store at version 1
// because none is.
func TestOpenLogsWhatItDidAboutOwnerSiteVersions(t *testing.T) {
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
	if out := open(); !strings.Contains(out, "schema versions 2 to 7 (owner_site, value_collisions, goat_revocations, onboard_action_outcomes, local tables) not applied: no site is set") {
		t.Fatalf("single-site Open on a version 1 store logged %q", out)
	}
	if out := open(WithSite(siteHub)); !strings.Contains(out, "applied schema versions 2 to 7 (owner_site, value_collisions, goat_revocations, onboard_action_outcomes, local tables): this console has a site") || !strings.Contains(out, "site=site_a") {
		t.Fatalf("first Open with a site logged %q", out)
	}
	if out := open(WithSite(siteHub)); strings.Contains(out, "schema version") {
		t.Fatalf("second Open with a site logged a migration line: %q", out)
	}
	if out := open(); !strings.Contains(out, "the schema is at version 7 and no site is set") {
		t.Fatalf("single-site Open on a version 2 store logged %q", out)
	}
}

// The log line names only the site versions an Open applied: a store already
// at version 6 (onboard_action_outcomes) that takes version 7 names local
// tables alone, and one at version 5 names only versions 6 and 7.
func TestSiteVersionsNamesOnlyTheVersionsApplied(t *testing.T) {
	for _, c := range []struct {
		from, last int
		want       string
	}{
		{2, 7, "versions 2 to 7 (owner_site, value_collisions, goat_revocations, onboard_action_outcomes, local tables)"},
		{6, 7, "versions 6 to 7 (onboard_action_outcomes, local tables)"},
		{7, 7, "version 7 (local tables)"},
	} {
		if got := siteVersions(c.from, c.last); got != c.want {
			t.Errorf("siteVersions(%d, %d) = %q, want %q", c.from, c.last, got, c.want)
		}
	}
}
