package orgstore

import (
	"context"
	"errors"
	"fmt"
	"testing"
	"time"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/pgtest"
)

// With a site, a merge and an unmerge are refused while a subscription of the
// org registry is not replicating, and made once every one is (rule X12,
// inventory C35). The test sets the store's own count function in its schema;
// the partition harness scenario console-x12-merge-refused-while-cut-off reads
// Spock's subscriptions across a real cut.
func TestMergeIsRefusedWhileCutOff(t *testing.T) {
	ctx := context.Background()
	a := openAt(t, pgtest.DSN(t), siteHub)
	base := fmt.Sprintf("h-%d", time.Now().UnixNano())
	x, y := base+"-x", base+"-y"
	mk(t, a, x)
	mk(t, a, y)
	notReplicating := func(n int) {
		t.Helper()
		if _, err := a.db.ExecContext(ctx, fmt.Sprintf(
			`CREATE OR REPLACE FUNCTION orgs_subscriptions_not_replicating() RETURNS bigint LANGUAGE sql AS 'SELECT %d::bigint'`, n)); err != nil {
			t.Fatal(err)
		}
	}

	notReplicating(1)
	if err := a.MergeOrg(x, y, "op", "cut off", true); !errors.Is(err, ErrCutOff) {
		t.Fatalf("merge while cut off: err = %v, want ErrCutOff", err)
	}
	var status string
	if err := a.db.GetContext(ctx, &status, `SELECT status FROM orgs WHERE id = $1`, x); err != nil || status != "active" {
		t.Fatalf("after the refused merge %s is %q, %v; want active", x, status, err)
	}
	notReplicating(0)
	if err := a.MergeOrg(x, y, "op", "joined", true); err != nil {
		t.Fatalf("merge while replicating: %v", err)
	}
	notReplicating(2)
	if err := a.UnmergeOrg(x, "op"); !errors.Is(err, ErrCutOff) {
		t.Fatalf("unmerge while cut off: err = %v, want ErrCutOff", err)
	}
	notReplicating(0)
	if err := a.UnmergeOrg(x, "op"); err != nil {
		t.Fatalf("unmerge while replicating: %v", err)
	}
}

// A single-site store has no peers and never refuses a merge for replication.
func TestSingleSiteMergeHasNoReplicationCheck(t *testing.T) {
	s, err := Open(pgtest.DSN(t))
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = s.Close() })
	base := fmt.Sprintf("h-%d", time.Now().UnixNano())
	mk(t, s, base+"-x")
	mk(t, s, base+"-y")
	if err := s.MergeOrg(base+"-x", base+"-y", "op", "single site", true); err != nil {
		t.Fatalf("single-site merge: %v", err)
	}
}
