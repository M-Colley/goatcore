package onboardstore

import (
	"context"
	"errors"
	"fmt"
	"strings"

	"github.com/jmoiron/sqlx"
)

// recoveryMintsSQL makes recovery_code_mints, the record of every recovery
// code the console mints (ADR 1319 decision 11): who minted it (minter), for
// which identity (subject), when, until when it signs in (expires_at, as
// Kratos returned it), why (reason), who approved it (approver, empty where
// no second person is required), and at which site. A recovery code is the
// one way into an account without a passkey, so its record is kept for good:
// the table is insert-only and replicates between sites with the identity
// (ReplicatedTables). Each row has a random id, so two sites minting while cut
// off write two rows that both replicate (inventory class 1). Like
// admin_invites it is made by every Open, with a site or without one.
const recoveryMintsSQL = `
CREATE TABLE IF NOT EXISTS recovery_code_mints (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    subject     TEXT COLLATE "C" NOT NULL,
    minter      TEXT COLLATE "C" NOT NULL,
    minted_at   BIGINT NOT NULL,
    expires_at  BIGINT NOT NULL,
    reason      TEXT COLLATE "C" NOT NULL,
    approver    TEXT COLLATE "C" NOT NULL DEFAULT '',
    site        TEXT COLLATE "C" NOT NULL DEFAULT ''
)`

// recoveryMintsGuardSQL makes recovery_code_mints insert-only. The trigger
// fires ALWAYS, also for a change replication applies.
var recoveryMintsGuardSQL = []string{
	`CREATE INDEX IF NOT EXISTS recovery_code_mints_subject ON recovery_code_mints (subject, minted_at)`,
	`CREATE OR REPLACE FUNCTION recovery_code_mints_insert_only() RETURNS trigger
	LANGUAGE plpgsql AS $$
	BEGIN
		RAISE EXCEPTION 'recovery_code_mints is insert-only: % refused', TG_OP;
	END $$`,
	`CREATE OR REPLACE TRIGGER recovery_code_mints_insert_only
		BEFORE UPDATE OR DELETE ON recovery_code_mints
		FOR EACH ROW EXECUTE FUNCTION recovery_code_mints_insert_only()`,
	`ALTER TABLE recovery_code_mints ENABLE ALWAYS TRIGGER recovery_code_mints_insert_only`,
}

// recoveryMintsLock serializes the table's making between consoles that open
// the store at once.
const recoveryMintsLock = 0x676f617472636d74 // "goatrcmt"

// openRecoveryMints makes recovery_code_mints and its guard, on every Open.
func openRecoveryMints(ctx context.Context, db *sqlx.DB) error {
	tx, err := db.BeginTxx(ctx, nil)
	if err != nil {
		return fmt.Errorf("recovery code mints: %w", err)
	}
	defer func() { _ = tx.Rollback() }()
	if _, err := tx.ExecContext(ctx, `SELECT pg_advisory_xact_lock($1)`, int64(recoveryMintsLock)); err != nil {
		return fmt.Errorf("recovery code mints: %w", err)
	}
	for _, q := range append([]string{recoveryMintsSQL}, recoveryMintsGuardSQL...) {
		if _, err := tx.ExecContext(ctx, q); err != nil {
			return fmt.Errorf("recovery code mints: %w", err)
		}
	}
	return tx.Commit()
}

// RecoveryMint is one row of recovery_code_mints. Times are Unix seconds.
type RecoveryMint struct {
	ID        string `db:"id"`
	Subject   string `db:"subject"`
	Minter    string `db:"minter"`
	MintedAt  int64  `db:"minted_at"`
	ExpiresAt int64  `db:"expires_at"`
	Reason    string `db:"reason"`
	Approver  string `db:"approver"`
	Site      string `db:"site"`
}

// RecordRecoveryMint writes the record of one minted recovery code at this
// site. Subject, minter and reason are required; the row's id is the
// database's.
func (s *Store) RecordRecoveryMint(ctx context.Context, m RecoveryMint) (string, error) {
	if strings.TrimSpace(m.Subject) == "" || strings.TrimSpace(m.Minter) == "" || strings.TrimSpace(m.Reason) == "" {
		return "", errors.New("record recovery mint: subject, minter and reason are required")
	}
	var id string
	err := s.db.GetContext(ctx, &id, `
		INSERT INTO recovery_code_mints (subject, minter, minted_at, expires_at, reason, approver, site)
		VALUES ($1, $2, $3, $4, $5, $6, $7) RETURNING id::text`,
		m.Subject, m.Minter, m.MintedAt, m.ExpiresAt, m.Reason, m.Approver, s.site.Site)
	if err != nil {
		return "", fmt.Errorf("record recovery mint for %s: %w", m.Subject, err)
	}
	return id, nil
}

// RecoveryMintsFor lists the recovery codes minted for one identity, oldest
// first, from every site whose rows have replicated here.
func (s *Store) RecoveryMintsFor(ctx context.Context, subject string) ([]RecoveryMint, error) {
	var out []RecoveryMint
	err := s.db.SelectContext(ctx, &out, `
		SELECT id::text AS id, subject, minter, minted_at, expires_at, reason, approver, site
		  FROM recovery_code_mints WHERE subject = $1 ORDER BY minted_at, id`, subject)
	if err != nil {
		return nil, fmt.Errorf("recovery mints for %s: %w", subject, err)
	}
	return out, nil
}
