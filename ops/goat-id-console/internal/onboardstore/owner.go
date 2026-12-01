package onboardstore

import (
	"context"
	"fmt"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/siteid"
)

// Owner site (ADR 1165; docs/design/island-mode-multi-writer.md §3.1, class 2).
//
// When the store's tables replicate between sites, every site holds its own
// copy of each row, and a guard on the row's status passes at each of them: a
// runner at two sites would both claim one approved proposal and both mint for
// it. owner_site names the one site that may claim a row or run a timer on it.
// It is the Spock node name of the site that created the row.
//
// The rules, with a site configured (WithSite):
//
//   - a new proposal, invite or action is owned by this site;
//   - a claim (ClaimProposal, ClaimAction) and a reaper (RequeueStaleClaims,
//     the release-claim requeue, ArchiveStaleInvites, the lazy invite expiry)
//     act only on rows this site owns;
//   - a row with an empty owner_site, written before the site was configured,
//     is the hub's, and stays so: no write ever fills it in, since a rewrite of
//     every such row at the hub could replace, on heal, a change another site
//     made to one of them while cut off (last-write-wins is per whole row).
//
// ClaimOffboard is not owner-filtered: an offboard may run at any site
// (docs/design/island-mode-write-inventory.md, C11).
//
// Single-site (no WithSite, or a zero identity): no statement names the
// column, every row is this console's, and the schema stays at version 1.

// ownerSiteSQL is migration version 2: owner_site on the three tables a claim
// or a reaper reads. Additive, and empty on every existing row.
const ownerSiteSQL = `
ALTER TABLE onboard_proposals ADD COLUMN IF NOT EXISTS owner_site TEXT COLLATE "C" NOT NULL DEFAULT '';
ALTER TABLE onboard_invites   ADD COLUMN IF NOT EXISTS owner_site TEXT COLLATE "C" NOT NULL DEFAULT '';
ALTER TABLE onboard_actions   ADD COLUMN IF NOT EXISTS owner_site TEXT COLLATE "C" NOT NULL DEFAULT '';
ALTER TABLE onboard_proposals ADD COLUMN IF NOT EXISTS claim_site TEXT COLLATE "C" NOT NULL DEFAULT '';
`

// OwnedTables are the tables that carry owner_site.
var OwnedTables = []string{"onboard_proposals", "onboard_invites", "onboard_actions"}

// Site returns the site identity the store was opened with.
func (s *Store) Site() siteid.Identity { return s.site }

// owns reports whether this site may claim or reap a row whose owner_site is
// owner. Single-site owns every row; the hub also owns rows with no owner.
func (s *Store) owns(owner string) bool {
	if s.site.SingleSite() {
		return true
	}
	return owner == s.site.Site || (owner == "" && s.site.IsHub())
}

// ownerFilter returns the SQL that restricts a statement to rows this site
// owns, as " AND ..." over the owner_site column named col, with its argument
// appended to args. Single-site it returns "" and args unchanged, so the
// statement does not name the column.
func (s *Store) ownerFilter(col string, args []any) (string, []any) {
	if s.site.SingleSite() {
		return "", args
	}
	args = append(args, s.site.Site)
	if s.site.IsHub() {
		return fmt.Sprintf(" AND (%s = $%d OR %s = '')", col, len(args), col), args
	}
	return fmt.Sprintf(" AND %s = $%d", col, len(args)), args
}

// ownerInsert extends an INSERT so the new row is owned by this site: col is
// appended to the column list, ph to the placeholder list, and the site to
// args. Single-site it adds nothing.
func (s *Store) ownerInsert(args []any) (col, ph string, out []any) {
	if s.site.SingleSite() {
		return "", "", args
	}
	args = append(args, s.site.Site)
	return ", owner_site", fmt.Sprintf(", $%d", len(args)), args
}

// actionOwner reads one action's owner_site. Only called with a site
// configured, when the column exists.
func (s *Store) actionOwner(ctx context.Context, id string) (string, error) {
	if s.site.SingleSite() {
		return "", nil
	}
	var owner string
	if err := s.db.GetContext(ctx, &owner, `SELECT owner_site FROM onboard_actions WHERE id = $1`, id); err != nil {
		return "", fmt.Errorf("read action owner: %w", err)
	}
	return owner, nil
}
