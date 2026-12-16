package onboardstore

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"log/slog"
	"strings"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/pgstore"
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
//   - a decision on a proposal (RecordSponsorApproval, DecideProposal), a
//     runner's result for one (SetProposalStatus, SetProposalResult), an
//     action's result (SetActionResult, SetReleaseActionResult, the reissue
//     result and its delivery record) and an edit of an invite's delivery
//     record (AddressInvite, RecordInviteSend) are written only at the owner
//     site; anywhere else they return ErrNotOwnerSite;
//   - so are the other writes on a proposal: a manifest or draft edit
//     (UpdateProposalManifest, SetProposalOrgSource, CompleteProposal,
//     UpdateDraftNote), the explicit private repository grants
//     (ApproveReviewedProposal, RecordSecurityAdvance, ProcessSecurityAdvance),
//     archive, restore and retry (ArchiveProposal, RestoreProposal,
//     RetryProposal) and the enrolled mark (MarkEnrolled);
//   - an action queued for a proposal is owned by the proposal's owner, at
//     whichever site it was queued, so the site that mints for a person is the
//     site that owns their record;
//   - an ssh key and an operator key are approved or rejected, an operator
//     key is collected, and a reactivation request is declined, only at the
//     owner site (C24, C27, C22); a request whose hold has ended is closed on
//     a read only at the owner site, and left as it is anywhere else;
//   - a row with an empty owner_site, written before the site was configured,
//     is the hub's, and stays so: no write ever fills it in, since a rewrite of
//     every such row at the hub could replace, on heal, a change another site
//     made to one of them while cut off (last-write-wins is per whole row).
//
// Revocations are not owner-filtered, because a revocation may be made at any
// site (docs/design/island-mode-write-inventory.md, class 3): the offboard
// mark, request and claim (C10, C11), the offboard leg's result written
// through SetProposalStatus and SetProposalResult, RevokeInvite (C14),
// RevokeSSHKey (C25) and RevokeOperatorKey (C28).
//
// Not owner-filtered either, by their class in the inventory: a submission of
// an ssh key, a request for an operator key or a reactivation request, which
// any site accepts (C23, C26: unique by value; C21: new rows), and an
// installer's report on an ssh key, which arrives from hosts at every site
// (C24, X9).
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

// ownerSiteKeysSQL is migration version 3: owner_site on the three tables whose
// decisions are made by the owner site (approve and reject of an ssh key or an
// operator key, collection of an operator key, decline of a reactivation
// request). Additive, and empty on every existing row.
const ownerSiteKeysSQL = `
ALTER TABLE ssh_keys                        ADD COLUMN IF NOT EXISTS owner_site TEXT COLLATE "C" NOT NULL DEFAULT '';
ALTER TABLE operator_keys                   ADD COLUMN IF NOT EXISTS owner_site TEXT COLLATE "C" NOT NULL DEFAULT '';
ALTER TABLE probation_reactivation_requests ADD COLUMN IF NOT EXISTS owner_site TEXT COLLATE "C" NOT NULL DEFAULT '';
`

// logOwnerSiteMigration states, once per Open, what happened to the owner_site
// schema versions (2 and 3): before is the database's version before this
// Open ran its migrations.
func logOwnerSiteMigration(before int, site siteid.Identity) {
	last := pgstore.MaxVersion(Migrations)
	switch {
	case site.SingleSite() && before < 2:
		slog.Info(fmt.Sprintf("onboarding store: schema %s not applied: no site is set (GOAT_SITE), so the store stays at version 1, the version store-migrate export copies back to SQLite", siteVersions(2, last)))
	case site.SingleSite():
		slog.Info(fmt.Sprintf("onboarding store: the schema is at version %d and no site is set (GOAT_SITE): the owner_site columns stay in place and are not read", before))
	case before < last:
		slog.Info("onboarding store: applied schema "+siteVersions(max(before+1, 2), last)+": this console has a site, so rows carry the site that owns them",
			slog.String("site", site.Site), slog.String("hub", site.Hub))
	}
}

// siteVersions names the site-only schema versions from to last, as a log
// line states them: "versions 2 to 10 (owner_site, value_collisions,
// goat_revocations, onboard_action_outcomes, local tables, offboard claims,
// operator key secrets, proposal keys)".
func siteVersions(from, last int) string {
	var names []string
	if from <= 3 {
		names = append(names, "owner_site")
	}
	if from <= 4 && last >= 4 {
		names = append(names, "value_collisions")
	}
	if from <= 5 && last >= 5 {
		names = append(names, "goat_revocations")
	}
	if from <= 6 && last >= 6 {
		names = append(names, "onboard_action_outcomes")
	}
	if from <= 7 && last >= 7 {
		names = append(names, "local tables")
	}
	if from <= 8 && last >= 8 {
		names = append(names, "offboard claims")
	}
	if from <= 9 && last >= 9 {
		names = append(names, "operator key secrets")
	}
	if last >= 10 {
		names = append(names, "proposal keys")
	}
	if from == last {
		return fmt.Sprintf("version %d (%s)", last, strings.Join(names, ", "))
	}
	return fmt.Sprintf("versions %d to %d (%s)", from, last, strings.Join(names, ", "))
}

// OwnedTables are the tables that carry owner_site.
var OwnedTables = []string{"onboard_proposals", "onboard_invites", "onboard_actions",
	"ssh_keys", "operator_keys", "probation_reactivation_requests"}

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

// Owns reports whether this site may write a row whose owner_site is owner.
// Handlers use it to refuse a write before its side effects start.
func (s *Store) Owns(owner string) bool { return s.owns(owner) }

// ownerOf reads the owner_site of one row of an owned table. found is false
// when the id is unknown. Only called with a site configured, when the column
// exists; table is one of the compile-time names in OwnedTables.
func (s *Store) ownerOf(ctx context.Context, table, id string) (owner string, found bool, err error) {
	err = s.db.GetContext(ctx, &owner, `SELECT owner_site FROM `+table+` WHERE id = $1`, id)
	if errors.Is(err, sqlErrNoRows()) {
		return "", false, nil
	}
	if err != nil {
		return "", false, fmt.Errorf("read %s owner: %w", table, err)
	}
	return owner, true, nil
}

// ownedElsewhere reports whether a write that matched no row was refused by
// the owner filter: the row exists and another site owns it. Always false
// single-site.
func (s *Store) ownedElsewhere(ctx context.Context, table, id string) (bool, error) {
	if s.site.SingleSite() {
		return false, nil
	}
	owner, found, err := s.ownerOf(ctx, table, id)
	if err != nil {
		return false, err
	}
	return found && !s.owns(owner), nil
}

// noRowErr is the error for an owner-filtered write that matched no row:
// ErrNotOwnerSite when another site owns the row, otherwise fallback, the
// error the write returned before it was owner-filtered.
func (s *Store) noRowErr(ctx context.Context, table, id string, fallback error) error {
	elsewhere, err := s.ownedElsewhere(ctx, table, id)
	if err != nil {
		return err
	}
	if elsewhere {
		return ErrNotOwnerSite
	}
	return fallback
}

// requireOwner returns ErrNotOwnerSite when another site owns the row, before
// a write that has work to do first (minting a key). Single-site: nil. An
// unknown id is left for the write itself to report.
func (s *Store) requireOwner(ctx context.Context, table, id string) error {
	return s.noRowErr(ctx, table, id, nil)
}

// ownedWriteLanded returns ErrNotOwnerSite when an owner-filtered UPDATE that
// had no row count check before matched no row because another site owns the
// row. Single-site, and for any other outcome, it returns nil, so the write
// reports what it always reported.
func (s *Store) ownedWriteLanded(ctx context.Context, table, id string, res sql.Result) error {
	if s.site.SingleSite() {
		return nil
	}
	if n, err := res.RowsAffected(); err != nil || n != 0 {
		return nil //nolint:nilerr // an unknown row count is treated as written, as before
	}
	return s.noRowErr(ctx, table, id, nil)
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

// ownerInsertAs is ownerInsert for a row owned by a named site rather than by
// this one: an action takes its proposal's owner. Single-site it adds nothing.
func (s *Store) ownerInsertAs(args []any, owner string) (col, ph string, out []any) {
	if s.site.SingleSite() {
		return "", "", args
	}
	args = append(args, owner)
	return ", owner_site", fmt.Sprintf(", $%d", len(args)), args
}
