package orgstore

import (
	"context"
	"fmt"
)

// cutOffSQL is migration version 5, applied only by a store opened with a
// site (rule X12, inventory C35). It adds orgs_subscriptions_not_replicating(),
// the number of this database's Spock subscriptions whose status is not
// replicating, and 0 where Spock is not installed.
//
// A merge rewrites many rows at once: the loser's status, its aliases, its
// parent edge and its children's edges. Made at two sites cut off from each
// other (X into Y at A, Y into X at B) the merges leave a loop of absorbed
// orgs that no row-by-row resolution undoes. A merge resolves a class 4
// collision, which exists only after heal, so a cut-off site gives up nothing
// it needs by refusing one: merge and unmerge are the one org write a site
// does not make while any subscription of the org registry is not replicating.
const cutOffSQL = `
CREATE OR REPLACE FUNCTION orgs_subscriptions_not_replicating() RETURNS bigint
LANGUAGE plpgsql STABLE AS $$
DECLARE n bigint;
BEGIN
  IF to_regclass('spock.subscription') IS NULL THEN
    RETURN 0;
  END IF;
  EXECUTE $q$SELECT count(*) FROM spock.sub_show_status() WHERE status <> 'replicating'$q$ INTO n;
  RETURN n;
END $$;
`

// refuseWhileCutOff refuses a merge or unmerge at a site whose org registry is
// not replicating with every peer. A single-site store has no peers.
func (s *Store) refuseWhileCutOff(ctx context.Context, what string) error {
	if s.site.SingleSite() {
		return nil
	}
	var n int64
	if err := s.db.GetContext(ctx, &n, `SELECT orgs_subscriptions_not_replicating()`); err != nil {
		return fmt.Errorf("org %s: read replication status: %w", what, err)
	}
	if n > 0 {
		return fmt.Errorf("%w: org %s is refused while this site's org registry is not replicating with every other site (%d subscription(s) not replicating); retry once the sites are joined again", ErrCutOff, what, n)
	}
	return nil
}
