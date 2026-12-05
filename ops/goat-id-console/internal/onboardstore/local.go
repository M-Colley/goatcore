package onboardstore

import (
	"context"
	"errors"
	"fmt"
	"time"
)

// LocalTables hold one site's own state and never replicate (design
// island-mode-multi-writer.md §3.2). They exist only in a store opened with a
// site (migration version 7); spock_mesh_admin_local_tables lists them, and
// ops/ci/check-admin-repset-tables.py holds the two lists equal.
var LocalTables = []string{"ssh_key_installs"}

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
