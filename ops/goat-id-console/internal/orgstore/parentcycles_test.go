package orgstore

import (
	"context"
	"fmt"
	"testing"
	"time"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/pgtest"
)

// A parent loop made one edge at each of two cut-off sites keeps both edges,
// under two different ids, and is one entry in the queue, named by its lowest
// org id (rule X3, inventory C33). The other site's edge is inserted as
// replication applies it: a plain insert that takes the column default.
func TestParentCycleIsOneQueueEntry(t *testing.T) {
	ctx := context.Background()
	a := openAt(t, pgtest.DSN(t), siteHub)
	base := fmt.Sprintf("h-%d", time.Now().UnixNano())
	x, y, z := base+"-x", base+"-y", base+"-z"
	for _, id := range []string{x, y, z} {
		if _, err := a.CreateOrg(Org{ID: id, Kind: "partner", Nation: "SVN", CreatedBy: "test"}); err != nil {
			t.Fatal(err)
		}
	}
	entries := func() (n int, detail string) {
		t.Helper()
		if err := a.db.GetContext(ctx, &n, `SELECT count(*) FROM value_collisions
			WHERE table_name = 'org_parent_edges' AND value IN ($1, $2, $3)`, x, y, z); err != nil {
			t.Fatalf("read value_collisions: %v", err)
		}
		if n == 1 {
			if err := a.db.GetContext(ctx, &detail, `SELECT detail FROM value_collisions
				WHERE table_name = 'org_parent_edges' AND value IN ($1, $2, $3)`, x, y, z); err != nil {
				t.Fatal(err)
			}
		}
		return n, detail
	}
	otherSite := func(org, parent string) {
		t.Helper()
		now := time.Now().Unix()
		if _, err := a.db.ExecContext(ctx, `INSERT INTO org_parent_edges (org_id, parent_id, valid_from, recorded_at, actor)
			VALUES ($1, $2, $3, $3, 'site_b')`, org, parent, now); err != nil {
			t.Fatalf("the other site's edge: %v", err)
		}
	}

	if err := a.SetParent(x, y, "op", "here"); err != nil {
		t.Fatal(err)
	}
	if n, _ := entries(); n != 0 {
		t.Fatalf("a chain with no loop: %d entries, want 0", n)
	}
	otherSite(y, x)
	var ids []int64
	if err := a.db.SelectContext(ctx, &ids, `SELECT id FROM org_parent_edges WHERE valid_to IS NULL AND org_id IN ($1, $2)`, x, y); err != nil {
		t.Fatal(err)
	}
	if len(ids) != 2 || ids[0] == ids[1] {
		t.Fatalf("open edge ids = %v, want two different ids", ids)
	}
	if n, detail := entries(); n != 1 || detail != fmt.Sprintf("parent cycle: %s %s", x, y) {
		t.Fatalf("a two-org loop: %d entries (%q), want 1 naming %s and %s", n, detail, x, y)
	}
	if err := a.SetParent(z, x, "op", "here"); err == nil {
		t.Fatal("SetParent under a loop: want the chain refused")
	}

	// Break the loop at y, then close a three-org loop the same way.
	if err := a.ClearParent(y, "op", "break"); err != nil {
		t.Fatal(err)
	}
	if n, _ := entries(); n != 0 {
		t.Fatalf("after the loop is broken: %d entries, want 0", n)
	}
	if err := a.SetParent(y, z, "op", "here"); err != nil {
		t.Fatal(err)
	}
	otherSite(z, x)
	if n, detail := entries(); n != 1 || detail != fmt.Sprintf("parent cycle: %s %s %s", x, y, z) {
		t.Fatalf("a three-org loop: %d entries (%q), want 1 naming all three", n, detail)
	}
}
