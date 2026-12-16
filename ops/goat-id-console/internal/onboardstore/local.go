package onboardstore

import (
	"context"
	"errors"
	"fmt"
	"time"
)

// LocalTables hold one site's own state and never replicate (design
// island-mode-multi-writer.md §3.2). spock_mesh_admin_local_tables lists them,
// and ops/ci/check-admin-repset-tables.py holds the two lists equal.
// onboard_security_advance holds the hub or single-site invitation history.
// operator_key_secrets holds an approved operator key's secret until its one
// collection (operatorkey_secret.go). onboard_proposal_keys holds a person's
// NetBird keys at the proposal's owner site (proposal_keys.go).
var LocalTables = []string{"ssh_key_installs", "offboard_claims", "operator_key_secrets", "onboard_proposal_keys", "onboard_security_advance"}

// localTablesSQL is migration version 7, applied only by a store opened with a
// site. It moves the installer's reports on an ssh key off the replicated
// ssh_keys row (inventory C24, rule X9).
//
// A host's installer reports a key installed, or skipped, at the site it
// reaches. Written to ssh_keys, that routine write carried the whole row to the
// other sites and, after a cut, could undo a revoke made there. The reports now
// go to ssh_key_installs, one row per key at this site, and the store reads
// keys through ssh_keys_effective: a key the replicated row says is approved
// reads as installed where this site holds an install report for it, with the
// report's time and skip note. A revoke, made on the replicated row, wins at
// every site.
const localTablesSQL = `
CREATE TABLE IF NOT EXISTS ssh_key_installs (
    key_id           TEXT COLLATE "C" PRIMARY KEY,
    installed_at     BIGINT NOT NULL DEFAULT 0,
    installed_by     TEXT COLLATE "C" NOT NULL DEFAULT '',
    skip_reason      TEXT COLLATE "C" NOT NULL DEFAULT '',
    skip_reported_by TEXT COLLATE "C" NOT NULL DEFAULT '',
    skip_reported_at BIGINT NOT NULL DEFAULT 0
);

CREATE OR REPLACE VIEW ssh_keys_effective AS
SELECT k.id, k.created_at, k.handle, k.email, k.env, k.key_type, k.key_body, k.comment, k.fingerprint,
       CASE WHEN k.status = 'approved' AND i.installed_at > 0 THEN 'installed' ELSE k.status END AS status,
       k.decided_by, k.decided_at,
       CASE WHEN k.status = 'approved' AND i.installed_at > 0 THEN i.installed_at ELSE k.installed_at END AS installed_at,
       k.expires_at, k.note,
       CASE WHEN k.status = 'approved' AND i.skip_reported_at > 0 THEN i.skip_reason ELSE k.skip_reason END AS skip_reason,
       CASE WHEN k.status = 'approved' AND i.skip_reported_at > 0 THEN i.skip_reported_by ELSE k.skip_reported_by END AS skip_reported_by,
       CASE WHEN k.status = 'approved' AND i.skip_reported_at > 0 THEN i.skip_reported_at ELSE k.skip_reported_at END AS skip_reported_at,
       k.owner_site
  FROM ssh_keys k LEFT JOIN ssh_key_installs i ON i.key_id = k.id;
`

// sshKeysRead is the relation the store reads ssh keys from: the table
// single-site, the view that adds this site's install reports with a site.
func (s *Store) sshKeysRead() string {
	if s.site.SingleSite() {
		return "ssh_keys"
	}
	return "ssh_keys_effective"
}

// markSSHKeyInstalledHere records an installer's report at this site. Only an
// approved key that this site has not yet seen installed takes one, as
// approved -> installed is the only move single-site.
func (s *Store) markSSHKeyInstalledHere(ctx context.Context, id, actor string) error {
	res, err := s.db.ExecContext(ctx, `
		INSERT INTO ssh_key_installs (key_id, installed_at, installed_by)
		SELECT id, $2, $3 FROM ssh_keys WHERE id = $1 AND status = $4
		ON CONFLICT (key_id) DO UPDATE
		   SET installed_at = EXCLUDED.installed_at, installed_by = EXCLUDED.installed_by,
		       skip_reason = '', skip_reported_by = '', skip_reported_at = 0
		 WHERE ssh_key_installs.installed_at = 0`,
		id, time.Now().Unix(), actor, SSHKeyApproved)
	if err != nil {
		return fmt.Errorf("record ssh key install: %w", err)
	}
	return s.localReportLanded(ctx, id, res.RowsAffected)
}

// recordSSHKeySkipHere records an installer's skip note at this site, for an
// approved key this site has not seen installed.
func (s *Store) recordSSHKeySkipHere(ctx context.Context, id, actor, reason string) error {
	res, err := s.db.ExecContext(ctx, `
		INSERT INTO ssh_key_installs (key_id, skip_reason, skip_reported_by, skip_reported_at)
		SELECT id, $2, $3, $4 FROM ssh_keys WHERE id = $1 AND status = $5
		ON CONFLICT (key_id) DO UPDATE
		   SET skip_reason = EXCLUDED.skip_reason, skip_reported_by = EXCLUDED.skip_reported_by,
		       skip_reported_at = EXCLUDED.skip_reported_at
		 WHERE ssh_key_installs.installed_at = 0`,
		id, reason, actor, time.Now().Unix(), SSHKeyApproved)
	if err != nil {
		return fmt.Errorf("record ssh key skip: %w", err)
	}
	return s.localReportLanded(ctx, id, res.RowsAffected)
}

// localReportLanded turns a report that wrote nothing into the error the
// single-site path gives: ErrNotFound for an unknown key, ErrSSHKeyWrongState
// for a key in another state.
func (s *Store) localReportLanded(ctx context.Context, id string, affected func() (int64, error)) error {
	n, err := affected()
	if err != nil {
		return fmt.Errorf("ssh key report: count affected rows: %w", err)
	}
	if n == 1 {
		return nil
	}
	if _, gerr := s.SSHKeyByID(ctx, id); gerr != nil {
		if errors.Is(gerr, ErrNotFound) {
			return ErrNotFound
		}
		return gerr
	}
	return ErrSSHKeyWrongState
}

// offboardClaimsSQL is migration version 8, applied only by a store opened
// with a site. It moves an offboard's claim off the replicated proposal row
// (inventory C11, class 3).
//
// Any site's runner may run an offboard: the NetBird and Kratos revokes are
// idempotent and land in the revocation ledgers. Its claim, the lease that
// stops a second runner at the same site from running it too, is that site's
// own business. Written to onboard_proposals it was one more write of the row
// both sites' results write, and so one more conflict on heal. With a site the
// claim is a row of offboard_claims, which never replicates; the proposal
// reads as offboarding at the site holding the claim, and the result moves
// the replicated row from offboard-requested to its outcome.
//
// A claim holds only the request it was taken on: one older than the row's
// offboard_requested_at belongs to an earlier offboard of the person, and
// this site reads and claims the new request as if it were not there.
const offboardClaimsSQL = `
CREATE TABLE IF NOT EXISTS offboard_claims (
    proposal_id TEXT COLLATE "C" PRIMARY KEY,
    site        TEXT COLLATE "C" NOT NULL,
    claimed_at  BIGINT NOT NULL
);
`

// effectiveStatus is the SQL for a proposal's status as this site reads it;
// with a site it appends the site to args and names it. A claim taken before
// the current request does not count.
func (s *Store) effectiveStatus(args []any) (string, []any) {
	if s.site.SingleSite() {
		return "status", args
	}
	args = append(args, s.site.Site)
	return fmt.Sprintf(`(CASE WHEN status = 'offboard-requested' AND EXISTS
	          (SELECT 1 FROM offboard_claims c WHERE c.proposal_id = onboard_proposals.id AND c.site = $%d
	                AND c.claimed_at >= onboard_proposals.offboard_requested_at)
	         THEN 'offboarding' ELSE status END)`, len(args)), args
}

// applyLocalRows gives proposals read from onboard_proposals what this site's
// own tables hold for them: the keys (proposal_keys.go) and the offboard
// claims.
func (s *Store) applyLocalRows(ctx context.Context, ps []Proposal) error {
	if err := s.applyLocalKeys(ctx, s.db, ps); err != nil {
		return err
	}
	return s.applyLocalClaims(ctx, ps)
}

// applyLocalClaims gives each proposal this site holds a claim on its current
// offboard request the claimed state: status offboarding, the claim's time,
// this site.
func (s *Store) applyLocalClaims(ctx context.Context, ps []Proposal) error {
	if s.site.SingleSite() {
		return nil
	}
	var ids []string
	for _, p := range ps {
		if p.Status == ProposalOffboardRequested {
			ids = append(ids, p.ID)
		}
	}
	if len(ids) == 0 {
		return nil
	}
	var claims []struct {
		ID string `db:"proposal_id"`
		At int64  `db:"claimed_at"`
	}
	if err := s.db.SelectContext(ctx, &claims,
		`SELECT proposal_id, claimed_at FROM offboard_claims WHERE proposal_id = ANY($1) AND site = $2`, ids, s.site.Site); err != nil {
		return fmt.Errorf("read offboard claims: %w", err)
	}
	at := map[string]int64{}
	for _, c := range claims {
		at[c.ID] = c.At
	}
	for i := range ps {
		if t, ok := at[ps[i].ID]; ok && ps[i].Status == ProposalOffboardRequested && t >= ps[i].OffboardRequestedAt {
			ps[i].Status, ps[i].ClaimedAt, ps[i].ClaimSite = ProposalOffboarding, t, s.site.Site
		}
	}
	return nil
}

// claimOffboardHere takes this site's claim on a queued offboard, replacing a
// claim left from an earlier request.
func (s *Store) claimOffboardHere(ctx context.Context, id string) (int64, error) {
	res, err := s.db.ExecContext(ctx, `
		INSERT INTO offboard_claims (proposal_id, site, claimed_at)
		SELECT id, $4, $2 FROM onboard_proposals WHERE id = $1 AND status = $3
		   AND NOT EXISTS (SELECT 1 FROM onboard_actions WHERE proposal_id = onboard_proposals.id AND status IN ('claimed', 'delivering'))
		ON CONFLICT (proposal_id) DO UPDATE SET site = EXCLUDED.site, claimed_at = EXCLUDED.claimed_at
		 WHERE offboard_claims.claimed_at < (SELECT offboard_requested_at FROM onboard_proposals WHERE id = EXCLUDED.proposal_id)`,
		id, time.Now().Unix(), ProposalOffboardRequested, s.site.Site)
	if err != nil {
		return 0, fmt.Errorf("claim offboard: %w", err)
	}
	return res.RowsAffected()
}

// requeueLocalOffboardClaims drops this site's offboard claims older than
// cutoff, so the offboard is queued here again. The replicated row is not
// written. It returns only the proposals still offboard-requested: a claim on
// an offboard another site's runner finished is dropped without re-queuing it.
func (s *Store) requeueLocalOffboardClaims(ctx context.Context, cutoff int64, note string) ([]Proposal, error) {
	var ps []Proposal
	if err := s.db.SelectContext(ctx, &ps,
		`WITH dropped AS (
		   DELETE FROM offboard_claims WHERE claimed_at <= $1 AND site = $2 RETURNING proposal_id)
		 SELECT p.* FROM onboard_proposals p JOIN dropped d ON d.proposal_id = p.id WHERE p.status = $3`,
		cutoff, s.site.Site, ProposalOffboardRequested); err != nil {
		return nil, fmt.Errorf("requeue stale offboard claims: %w", err)
	}
	for i := range ps {
		ps[i].ClaimedAt = 0
		ps[i].Note = note
	}
	return ps, nil
}

// setOffboardResultHere records the result of an offboard this site claimed,
// moving the replicated row from offboard-requested to the outcome, and drops
// the claim. A result the row no longer takes, because another site's result
// landed first, is refused and still drops the claim. Any site's result is accepted: both sites' runners may cut the
// same person, and the result is the same. A row the replicated record already
// says is offboarding (claimed before schema version 8, or by a site not yet
// on it) takes its result as before.
func (s *Store) setOffboardResultHere(ctx context.Context, id, status, note, operatorAudit string) error {
	tx, err := s.db.BeginTxx(ctx, nil)
	if err != nil {
		return fmt.Errorf("set offboard result: %w", err)
	}
	defer func() { _ = tx.Rollback() }()
	res, err := tx.ExecContext(ctx,
		`UPDATE onboard_proposals SET status = $1,
		   note = CASE WHEN $2 <> '' THEN $3 ELSE note END,
		   offboard_operator_audit = $4
		 WHERE id = $5 AND (status = $8 OR (status = $6
		   AND EXISTS (SELECT 1 FROM offboard_claims c WHERE c.proposal_id = onboard_proposals.id AND c.site = $7)))`,
		status, note, note, operatorAudit, id, ProposalOffboardRequested, s.site.Site, ProposalOffboarding)
	if err != nil {
		return fmt.Errorf("set offboard result: %w", err)
	}
	if n, err := res.RowsAffected(); err != nil {
		return fmt.Errorf("set offboard result: count affected rows: %w", err)
	} else if n == 0 {
		if _, err := tx.ExecContext(ctx,
			`DELETE FROM offboard_claims WHERE proposal_id = $1 AND site = $2
			   AND NOT EXISTS (SELECT 1 FROM onboard_proposals WHERE id = $1 AND status = $3)`,
			id, s.site.Site, ProposalOffboardRequested); err != nil {
			return fmt.Errorf("set offboard result: drop the claim: %w", err)
		}
		if err := tx.Commit(); err != nil {
			return fmt.Errorf("set offboard result: drop the claim: %w", err)
		}
		return ErrNotFound
	}
	if _, err := tx.ExecContext(ctx, `DELETE FROM offboard_claims WHERE proposal_id = $1 AND site = $2`, id, s.site.Site); err != nil {
		return fmt.Errorf("set offboard result: drop the claim: %w", err)
	}
	return tx.Commit()
}
