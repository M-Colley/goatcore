package orgstore

import (
	"bytes"
	"context"
	"errors"
	"log/slog"
	"strings"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/pgstore"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/pgtest"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/siteid"
)

var (
	siteHub   = siteid.Identity{Site: "site_a", Hub: "site_a"}
	siteOther = siteid.Identity{Site: "site_b", Hub: "site_a"}
)

func openAt(t *testing.T, dsn string, site siteid.Identity) *Store {
	t.Helper()
	s, err := Open(dsn, WithSite(site))
	if err != nil {
		t.Fatalf("open at %+v: %v", site, err)
	}
	t.Cleanup(func() { _ = s.Close() })
	return s
}

func registered(t *testing.T, by *Store, id string) {
	t.Helper()
	if _, err := by.CreateOrg(Org{ID: id, Kind: "partner", Nation: "SVN", CreatedBy: "test"}); err != nil {
		t.Fatalf("create %s: %v", id, err)
	}
}

func rename(at *Store, id, name string) error {
	_, err := at.UpdateOrg(id, OrgUpdate{DisplayName: &name})
	return err
}

func version(t *testing.T, s *Store) int {
	t.Helper()
	v, err := pgstore.SchemaVersion(context.Background(), s.db)
	if err != nil {
		t.Fatal(err)
	}
	return v
}

// UpdateOrg is the registry's one class 2 write (inventory C32): the owner
// site edits; any other site, the hub included, is refused and changes
// nothing; an org with no owner is the hub's; single-site is unchanged on the
// version 1 schema.
func TestUpdateOrgIsMadeOnlyAtTheOwnerSite(t *testing.T) {
	t.Run("single-site unchanged", func(t *testing.T) {
		s, err := Open(pgtest.DSN(t))
		if err != nil {
			t.Fatal(err)
		}
		t.Cleanup(func() { _ = s.Close() })
		registered(t, s, "solo")
		if err := rename(s, "solo", "Solo"); err != nil {
			t.Fatalf("single-site update: %v", err)
		}
		if v := version(t, s); v != 1 {
			t.Fatalf("schema version = %d, want 1", v)
		}
	})

	dsn := pgtest.DSN(t)
	single, err := Open(dsn)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = single.Close() })
	registered(t, single, "older")
	a := openAt(t, dsn, siteHub)
	b := openAt(t, dsn, siteOther)
	if v := version(t, a); v != 5 {
		t.Fatalf("schema version with a site = %d, want 5", v)
	}
	registered(t, a, "of-a")
	registered(t, b, "of-b")
	if v, err := b.GetOrg("of-b"); err != nil || v.OwnerSite != "site_b" {
		t.Fatalf("new org at site_b = %+v, %v; want owner site_b", v, err)
	}

	if err := rename(b, "of-b", "Of B"); err != nil {
		t.Fatalf("update at the owner: %v", err)
	}
	if err := rename(a, "of-b", "Changed at the hub"); !errors.Is(err, ErrNotOwnerSite) {
		t.Fatalf("update at the hub of a site_b org: err = %v, want ErrNotOwnerSite", err)
	}
	if v, _ := b.GetOrg("of-b"); v.DisplayName != "Of B" {
		t.Fatalf("the refused update changed the org: %+v", v)
	}
	if err := rename(b, "of-a", "x"); !errors.Is(err, ErrNotOwnerSite) {
		t.Fatalf("update at site_b of a site_a org: err = %v, want ErrNotOwnerSite", err)
	}
	if err := rename(b, "older", "x"); !errors.Is(err, ErrNotOwnerSite) {
		t.Fatalf("update at site_b of an unowned org: err = %v, want ErrNotOwnerSite", err)
	}
	if err := rename(a, "older", "Older"); err != nil {
		t.Fatalf("update at the hub of an unowned org: %v", err)
	}
	if err := rename(b, "no-such-org", "x"); !errors.Is(err, ErrNotFound) {
		t.Fatalf("update of an unknown org: err = %v, want ErrNotFound", err)
	}

	// The other registry writes are of other classes and stay open at every
	// site: an alias, a parent edge and a negative pair on an org site_b owns.
	if err := a.AddAlias("of-b-alias", "of-b", "name-variant", "test"); err != nil {
		t.Fatalf("alias at site_a on a site_b org: %v", err)
	}
	if err := a.SetParent("of-b", "of-a", "test", "structure"); err != nil {
		t.Fatalf("parent edge at site_a on a site_b org: %v", err)
	}
	if err := a.RecordNegativePair("Of Bee", "of-b", "test"); err != nil {
		t.Fatalf("negative pair at site_a on a site_b org: %v", err)
	}
}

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
	if out := open(); !strings.Contains(out, "schema versions 2 to 5 (owner_site, value_collisions, parent cycles, merge check) not applied: no site is set") {
		t.Fatalf("single-site Open on a version 1 registry logged %q", out)
	}
	if out := open(WithSite(siteHub)); !strings.Contains(out, "applied schema versions 2 to 5 (owner_site, value_collisions, parent cycles, merge check): this console has a site") {
		t.Fatalf("first Open with a site logged %q", out)
	}
	if out := open(WithSite(siteHub)); strings.Contains(out, "schema version") {
		t.Fatalf("second Open with a site logged a migration line: %q", out)
	}
	if out := open(); !strings.Contains(out, "the schema is at version 5 and no site is set") {
		t.Fatalf("single-site Open on a version 2 registry logged %q", out)
	}
}

// An org console started with no site on an org registry at schema version 2
// whose orgs table replicates refuses to open: with no owner filter it would
// edit every site's orgs (review of the keys' owner_site). The test stands in
// for Spock's catalog with a table of the same name and the column read.
func TestSingleSiteOpenRefusesAReplicatedOrgRegistry(t *testing.T) {
	ctx := context.Background()
	dsn := pgtest.DSN(t)
	s := openAt(t, dsn, siteid.Identity{Site: "site_a", Hub: "site_a"})
	for _, q := range []string{
		`CREATE SCHEMA IF NOT EXISTS spock`,
		`CREATE TABLE IF NOT EXISTS spock.replication_set_table (set_id oid, set_reloid regclass)`,
		`INSERT INTO spock.replication_set_table VALUES (1, to_regclass(quote_ident(current_schema()) || '.orgs'))`,
	} {
		if _, err := s.db.ExecContext(ctx, q); err != nil {
			t.Fatalf("%s: %v", q, err)
		}
	}
	t.Cleanup(func() {
		_, _ = s.db.ExecContext(context.Background(), `DELETE FROM spock.replication_set_table
			WHERE set_reloid = to_regclass(quote_ident(current_schema()) || '.orgs')`)
	})
	if _, err := Open(dsn); err == nil || !strings.Contains(err.Error(), "GOAT_SITE") {
		t.Fatalf("Open with no site on a replicated version 2 org registry: err = %v, want a refusal naming GOAT_SITE", err)
	}
}
