package onboardstore

import (
	"context"
	"fmt"

	"github.com/jmoiron/sqlx"
)

// Revocation ledger kinds (design island-mode-multi-writer.md §3.1, class 3).
const (
	LedgerInvite      = "console.invite"
	LedgerOperatorKey = "console.operator_key"
)

// revocationLedgerSQL is migration version 5, applied only by a store opened
// with a site (design island-mode-multi-writer.md §3.1, class 3: a revocation
// is a ledger row). It adds goat_revocations, the ADR 1193 ledger in the
// shape the portal registry's has (its migration 0005), with the kinds
// console.invite and console.operator_key. Every statement applies again
// over itself. The two views that read an invite's and an operator key's
// revocation from the ledger, onboard_invites_effective and
// operator_keys_effective, are made by every Open of a database that holds
// the ledger (ledgerViewsSQL), so each has every column of its table.
//
// No reinstatement exists for the console's kinds, so the ledger refuses a
// reinstate row for them: one would cancel a revoke made before or after it.
//
// A subject is revoked while a revoke row for it is not named by a reinstate
// row; no timestamp enters that decision. A revoke row's id is derived from
// its kind and subject, so two sites revoking one subject while cut off write
// one row, which Spock resolves as insert_exists. The ledger is insert-only:
// an UPDATE is refused, except the one Spock's apply makes to that row (the
// session in replica mode, the id, kind, subject, action and cancels
// unchanged), and a DELETE is refused. The trigger fires ALWAYS, also for a
// change replication applies.
const revocationLedgerSQL = `
CREATE TABLE IF NOT EXISTS goat_revocations (
    id          uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    kind        text        COLLATE "C" NOT NULL CHECK (kind IN ('console.invite', 'console.operator_key')),
    subject_id  text        COLLATE "C" NOT NULL,
    action      text        COLLATE "C" NOT NULL CHECK (action IN ('revoke', 'reinstate')),
    at          timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor       text        COLLATE "C" NOT NULL DEFAULT current_user,
    site        text        COLLATE "C" NOT NULL DEFAULT '',
    cancels     uuid[],
    CONSTRAINT goat_revocations_cancels_on_reinstate CHECK (action = 'reinstate' OR cancels IS NULL)
);
CREATE INDEX IF NOT EXISTS goat_revocations_subject ON goat_revocations (kind, subject_id);

CREATE OR REPLACE FUNCTION goat_revocations_immutable() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'UPDATE'
     AND current_setting('session_replication_role') = 'replica'
     AND (NEW.id, NEW.kind, NEW.subject_id, NEW.action, NEW.cancels)
         IS NOT DISTINCT FROM (OLD.id, OLD.kind, OLD.subject_id, OLD.action, OLD.cancels) THEN
    RETURN NEW;
  END IF;
  RAISE EXCEPTION '% is insert-only: % refused', TG_TABLE_NAME, TG_OP;
END $$;
CREATE OR REPLACE TRIGGER goat_revocations_immutable BEFORE UPDATE OR DELETE ON goat_revocations
  FOR EACH ROW EXECUTE FUNCTION goat_revocations_immutable();
ALTER TABLE goat_revocations ENABLE ALWAYS TRIGGER goat_revocations_immutable;
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint
                  WHERE conrelid = 'goat_revocations'::regclass
                    AND conname = 'goat_revocations_console_revoke_only') THEN
    ALTER TABLE goat_revocations ADD CONSTRAINT goat_revocations_console_revoke_only
      CHECK (kind NOT IN ('console.invite', 'console.operator_key') OR action = 'revoke');
  END IF;
END $$;

CREATE OR REPLACE FUNCTION goat_revoked(p_kind text, p_subject text) RETURNS boolean
LANGUAGE sql STABLE AS $$
  SELECT EXISTS (
    SELECT 1 FROM goat_revocations r
     WHERE r.kind = p_kind AND r.subject_id = p_subject AND r.action = 'revoke'
       AND NOT EXISTS (
         SELECT 1 FROM goat_revocations c
          WHERE c.kind = p_kind AND c.subject_id = p_subject AND c.action = 'reinstate'
            AND r.id = ANY (c.cancels)))
$$;

CREATE OR REPLACE FUNCTION goat_revoked_at(p_kind text, p_subject text) RETURNS bigint
LANGUAGE sql STABLE AS $$
  SELECT extract(epoch FROM min(r.at))::bigint FROM goat_revocations r
   WHERE r.kind = p_kind AND r.subject_id = p_subject AND r.action = 'revoke'
$$;

CREATE OR REPLACE FUNCTION goat_revoked_by(p_kind text, p_subject text) RETURNS text
LANGUAGE sql STABLE AS $$
  SELECT r.actor FROM goat_revocations r
   WHERE r.kind = p_kind AND r.subject_id = p_subject AND r.action = 'revoke'
   ORDER BY r.at, r.id LIMIT 1
$$;

`

// ledgerViewsSQL makes the two views over the tables as they stand, so a
// column a table gained since the last Open is in its view.
const ledgerViewsSQL = `
-- The invites and operator keys as every reader sees them: a subject with a
-- revoke in the ledger is revoked, and a revoked key holds no secret. With
-- operator_key_secrets (version 9) a key's secret is the one this site holds.
-- Every other column is the table's, in its order.
DO $$
DECLARE
  cols text;
  secret_expr text := CASE WHEN to_regclass('operator_key_secrets') IS NULL THEN 'k.secret'
    ELSE 'coalesce((SELECT ks.secret FROM operator_key_secrets ks WHERE ks.key_id = k.id), k.secret)' END;
BEGIN
  SELECT string_agg(CASE a.attname
           WHEN 'status' THEN 'CASE WHEN goat_revoked(''console.invite'', i.id) THEN ''revoked''::text COLLATE "C" ELSE i.status END AS status'
           WHEN 'revoked_at' THEN 'CASE WHEN goat_revoked(''console.invite'', i.id) THEN coalesce(i.revoked_at, goat_revoked_at(''console.invite'', i.id)) ELSE i.revoked_at END AS revoked_at'
           ELSE format('i.%I', a.attname) END, ', ' ORDER BY a.attnum)
    INTO cols
    FROM pg_attribute a
   WHERE a.attrelid = 'onboard_invites'::regclass AND a.attnum > 0 AND NOT a.attisdropped;
  EXECUTE 'DROP VIEW IF EXISTS onboard_invites_effective';
  EXECUTE 'CREATE VIEW onboard_invites_effective AS SELECT ' || cols || ' FROM onboard_invites i';

  SELECT string_agg(CASE a.attname
           WHEN 'status' THEN 'CASE WHEN goat_revoked(''console.operator_key'', k.id) THEN ''revoked''::text COLLATE "C" ELSE k.status END AS status'
           WHEN 'secret' THEN 'CASE WHEN goat_revoked(''console.operator_key'', k.id) THEN ''''::text COLLATE "C" ELSE ' || secret_expr || ' END AS secret'
           WHEN 'revoked_at' THEN 'CASE WHEN goat_revoked(''console.operator_key'', k.id) AND k.revoked_at = 0 THEN coalesce(goat_revoked_at(''console.operator_key'', k.id), 0) ELSE k.revoked_at END AS revoked_at'
           WHEN 'revoked_by' THEN 'CASE WHEN goat_revoked(''console.operator_key'', k.id) AND k.revoked_by = '''' THEN coalesce(goat_revoked_by(''console.operator_key'', k.id), '''')::text COLLATE "C" ELSE k.revoked_by END AS revoked_by'
           ELSE format('k.%I', a.attname) END, ', ' ORDER BY a.attnum)
    INTO cols
    FROM pg_attribute a
   WHERE a.attrelid = 'operator_keys'::regclass AND a.attnum > 0 AND NOT a.attisdropped;
  EXECUTE 'DROP VIEW IF EXISTS operator_keys_effective';
  EXECUTE 'CREATE VIEW operator_keys_effective AS SELECT ' || cols || ' FROM operator_keys k';
END $$;
`

// ledgerViewsLock serializes the views' remaking between consoles that open
// one database at once.
const ledgerViewsLock = 0x676f61746c656467 // "goatledg"

// openLedger reports whether the database holds the ledger, and when it does,
// makes its views over the tables as they stand. The database decides, not
// this console's site: a console opened with no site on a database that
// holds the ledger reads and writes revocations through it.
func openLedger(ctx context.Context, db *sqlx.DB) (bool, error) {
	var present bool
	if err := db.GetContext(ctx, &present, `SELECT to_regclass('goat_revocations') IS NOT NULL`); err != nil {
		return false, fmt.Errorf("look up goat_revocations: %w", err)
	}
	if !present {
		return false, nil
	}
	tx, err := db.BeginTxx(ctx, nil)
	if err != nil {
		return false, fmt.Errorf("ledger views: %w", err)
	}
	defer func() { _ = tx.Rollback() }()
	if _, err := tx.ExecContext(ctx, `SELECT pg_advisory_xact_lock($1)`, int64(ledgerViewsLock)); err != nil {
		return false, fmt.Errorf("ledger views: %w", err)
	}
	if _, err := tx.ExecContext(ctx, ledgerViewsSQL); err != nil {
		return false, fmt.Errorf("ledger views: %w", err)
	}
	if err := tx.Commit(); err != nil {
		return false, fmt.Errorf("ledger views: %w", err)
	}
	return true, nil
}

// hasLedger reports whether this store records revocations in
// goat_revocations: the database it opened holds the ledger.
func (s *Store) hasLedger() bool { return s.ledger }

// invitesFrom and operatorKeysFrom name the relation a read takes invites and
// operator keys from, aliased to the table's name so a query's column
// references are the same either way.
func (s *Store) invitesFrom() string {
	if s.hasLedger() {
		return "onboard_invites_effective AS onboard_invites"
	}
	return "onboard_invites"
}

func (s *Store) operatorKeysFrom() string {
	return s.operatorKeysView() + " AS operator_keys"
}

// operatorKeysView is the relation itself, for a query that gives it an
// alias of its own.
func (s *Store) operatorKeysView() string {
	if s.hasLedger() {
		return "operator_keys_effective"
	}
	return "operator_keys"
}

// writeRevocation records one revoke of a subject in the ledger. The row's id
// is derived from the kind and the subject, so a second revoke, here or at
// another site, is the same row.
func (s *Store) writeRevocation(ctx context.Context, tx *sqlx.Tx, kind, subject, actor string) error {
	if actor == "" {
		actor = "console"
	}
	if _, err := tx.ExecContext(ctx, `
		INSERT INTO goat_revocations (id, kind, subject_id, action, actor, site)
		VALUES (md5($1::text || ':' || $2::text || ':revoke')::uuid, $1, $2, 'revoke', $3, $4)
		ON CONFLICT (id) DO NOTHING`, kind, subject, actor, s.site.Site); err != nil {
		return fmt.Errorf("record %s revocation: %w", kind, err)
	}
	return nil
}

// revoked reports whether the ledger holds a revoke of the subject; false for
// a store with no ledger.
func (s *Store) revoked(ctx context.Context, q sqlx.QueryerContext, kind, subject string) (bool, error) {
	if !s.hasLedger() {
		return false, nil
	}
	var r bool
	if err := sqlx.GetContext(ctx, q, &r, `SELECT goat_revoked($1, $2)`, kind, subject); err != nil {
		return false, fmt.Errorf("read %s revocation: %w", kind, err)
	}
	return r, nil
}
