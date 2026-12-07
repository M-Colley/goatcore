package onboardstore

import (
	"context"
	"fmt"

	"github.com/jmoiron/sqlx"
)

// operatorKeySecretsSQL is migration version 9, applied only by a store opened
// with a site (design island-mode-multi-writer.md §3.2, inventory C27). An
// approved operator key's secret waits in operator_key_secrets, a table of
// this site's own that no replication set carries, until its one collection
// removes it. The replicated operator_keys row keeps the status, the
// fingerprint and the delivery time, and its secret column stays empty, so no
// other site's database ever holds a live key.
//
// A secret a version 8 row holds moves into the table. Every site reaches this
// version before the store joins a replication set (spock_mesh_schema_floor),
// so at that point a row's secret is held only by the database that approved
// the key.
const operatorKeySecretsSQL = `
CREATE TABLE IF NOT EXISTS operator_key_secrets (
    key_id TEXT COLLATE "C" PRIMARY KEY,
    secret TEXT COLLATE "C" NOT NULL CHECK (secret <> '')
);
INSERT INTO operator_key_secrets (key_id, secret)
SELECT id, secret FROM operator_keys WHERE secret <> ''
ON CONFLICT (key_id) DO NOTHING;
UPDATE operator_keys SET secret = '' WHERE secret <> '';
`

// openLocalSecrets reports whether the database holds operator_key_secrets.
// The database decides, as for the ledger: a console opened with no site on a
// database at version 9 keeps secrets where that database keeps them.
func openLocalSecrets(ctx context.Context, db *sqlx.DB) (bool, error) {
	var present bool
	if err := db.GetContext(ctx, &present, `SELECT to_regclass('operator_key_secrets') IS NOT NULL`); err != nil {
		return false, fmt.Errorf("look up operator_key_secrets: %w", err)
	}
	return present, nil
}

// operatorKeySecretRead is the expression a read of operator_keys takes a
// key's secret from: the column, or with a local table this site's held
// secret.
func (s *Store) operatorKeySecretRead(alias string) string {
	if !s.localSecrets {
		return alias + ".secret"
	}
	return "coalesce((SELECT ks.secret FROM operator_key_secrets ks WHERE ks.key_id = " + alias + ".id), " + alias + ".secret)"
}

// holdOperatorKeySecret stores an approved key's secret at this site, in the
// approval's transaction.
func holdOperatorKeySecret(ctx context.Context, tx *sqlx.Tx, id, secret string) error {
	if _, err := tx.ExecContext(ctx,
		`INSERT INTO operator_key_secrets (key_id, secret) VALUES ($1, $2)`, id, secret); err != nil {
		return fmt.Errorf("hold operator key secret: %w", err)
	}
	return nil
}

// dropOperatorKeySecret removes the secret this site holds for a key, if any.
func dropOperatorKeySecret(ctx context.Context, tx *sqlx.Tx, id string) error {
	if _, err := tx.ExecContext(ctx, `DELETE FROM operator_key_secrets WHERE key_id = $1`, id); err != nil {
		return fmt.Errorf("drop operator key secret: %w", err)
	}
	return nil
}
