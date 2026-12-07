package registry_test

import (
	"slices"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registry"
)

// Every table of the registry at the current version has a multi-writer
// class (design island-mode-multi-writer.md §3, §5.3): it is in exactly one
// of ReplicatedTables, which the registry's replication set carries, and
// LocalTables, which each site keeps for itself. A table in neither list is
// in no replication set, so a row written at one site never reaches another.
// schema_migrations is the migration runner's own record and has no class.
func TestEveryRegistryTableIsReplicatedOrLocal(t *testing.T) {
	r := open(t)
	rows, err := r.DB().QueryContext(t.Context(),
		`SELECT table_name FROM information_schema.tables
		  WHERE table_schema = current_schema() AND table_type = 'BASE TABLE'`)
	if err != nil {
		t.Fatal(err)
	}
	defer rows.Close()
	var found int
	for rows.Next() {
		var name string
		if err := rows.Scan(&name); err != nil {
			t.Fatal(err)
		}
		if name == "schema_migrations" {
			continue
		}
		found++
		rep := slices.Contains(registry.ReplicatedTables, name)
		loc := slices.Contains(registry.LocalTables, name)
		switch {
		case rep && loc:
			t.Errorf("%s is listed both replicated and local", name)
		case !rep && !loc:
			t.Errorf("%s is in neither ReplicatedTables nor LocalTables: no replication set carries it", name)
		}
	}
	if err := rows.Err(); err != nil {
		t.Fatal(err)
	}
	if found != len(registry.Tables) {
		t.Errorf("the registry has %d tables besides schema_migrations; Tables lists %d", found, len(registry.Tables))
	}
}
