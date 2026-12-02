package main

import (
	"bytes"
	"context"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/onboardstore"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/orgstore"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/pgstore"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/pgtest"
)

// Every store-migrate command that opens a Postgres database refuses one at a
// schema version above the highest this binary reads: it exits non-zero, says
// which version the database is at and which this binary reads, writes
// nothing to the database and leaves no SQLite file behind.
func TestCommandsRefuseANewerSchema(t *testing.T) {
	for _, st := range []struct {
		name, flag string
		open       func(dsn string) error
		max        int
	}{
		{"onboard", "--onboard-dsn", func(dsn string) error {
			s, err := onboardstore.Open(dsn)
			if err != nil {
				return err
			}
			return s.Close()
		}, pgstore.MaxVersion(onboardstore.Migrations)},
		{"org", "--org-dsn", func(dsn string) error {
			s, err := orgstore.Open(dsn)
			if err != nil {
				return err
			}
			return s.Close()
		}, pgstore.MaxVersion(orgstore.Migrations)},
	} {
		t.Run(st.name, func(t *testing.T) {
			dsn := pgtest.DSN(t)
			if err := st.open(dsn); err != nil {
				t.Fatal(err)
			}
			pgtest.StampSchemaVersion(t, dsn, st.max+1)
			before := pgtest.Snapshot(t, dsn)
			dir := t.TempDir()
			exported := filepath.Join(dir, "exported.db")
			source := filepath.Join(dir, "source.db")
			if err := os.WriteFile(source, nil, 0o600); err != nil {
				t.Fatal(err)
			}
			sqliteFlag := "--" + st.name + "-sqlite"

			commands := map[string][]string{
				"export": {"export", "--store", st.name, st.flag, dsn, sqliteFlag, exported},
				"import": {"import", "--store", st.name, st.flag, dsn, sqliteFlag, source},
				"dump":   {"dump", "--store", st.name, "--dsn", dsn},
			}
			for name, args := range commands {
				var out, errOut bytes.Buffer
				code := run(context.Background(), args, &out, &errOut)
				if code == 0 {
					t.Fatalf("%s exited 0 on a newer schema; stdout %q", name, out.String())
				}
				for _, want := range []string{
					"schema version " + strconv.Itoa(st.max+1),
					"reads up to version " + strconv.Itoa(st.max),
					"restore the backup taken before the upgrade",
				} {
					if !strings.Contains(errOut.String(), want) {
						t.Fatalf("%s stderr %q does not say %q", name, errOut.String(), want)
					}
				}
				if after := pgtest.Snapshot(t, dsn); after != before {
					t.Fatalf("%s changed the database:\nbefore:\n%s\nafter:\n%s", name, before, after)
				}
			}
			if _, err := os.Stat(exported); !os.IsNotExist(err) {
				t.Fatalf("export left a file behind (stat err %v)", err)
			}
			if _, err := os.Stat(exported + ".partial"); !os.IsNotExist(err) {
				t.Fatalf("export left a partial file behind (stat err %v)", err)
			}
		})
	}
}
