package onboardstore

import (
	"context"
	"fmt"

	"github.com/jmoiron/sqlx"
)

// proposalKeysSQL is migration version 10, applied only by a store opened with
// a site (design island-mode-multi-writer.md §3.2, inventory C8). The NetBird
// keys the runner minted for a person, the setup key and the handset key, wait
// in onboard_proposal_keys, a table of this site's own that no replication set
// carries. Only the proposal's owner site writes them (SetProposalResult, a
// reissue, a restore), so the keys are held where the person's welcome package
// is sent from and nowhere else. The replicated onboard_proposals row keeps
// both columns empty.
//
// Keys a version 9 row holds move into the table. Every site reaches this
// version before the store joins a replication set (spock_mesh_schema_floor),
// so at that point a row's keys are held only by the database that wrote them.
const proposalKeysSQL = `
CREATE TABLE IF NOT EXISTS onboard_proposal_keys (
    proposal_id TEXT COLLATE "C" PRIMARY KEY,
    setup_key   TEXT COLLATE "C" NOT NULL DEFAULT '',
    handset_key TEXT COLLATE "C" NOT NULL DEFAULT ''
);
INSERT INTO onboard_proposal_keys (proposal_id, setup_key, handset_key)
SELECT id, setup_key, handset_key FROM onboard_proposals WHERE setup_key <> '' OR handset_key <> ''
ON CONFLICT (proposal_id) DO NOTHING;
UPDATE onboard_proposals SET setup_key = '', handset_key = '' WHERE setup_key <> '' OR handset_key <> '';
`

// openLocalProposalKeys reports whether the database holds
// onboard_proposal_keys. The database decides, as for operator key secrets: a
// console opened with no site on a database at version 10 keeps the keys where
// that database keeps them.
func openLocalProposalKeys(ctx context.Context, db *sqlx.DB) (bool, error) {
	var present bool
	if err := db.GetContext(ctx, &present, `SELECT to_regclass('onboard_proposal_keys') IS NOT NULL`); err != nil {
		return false, fmt.Errorf("look up onboard_proposal_keys: %w", err)
	}
	return present, nil
}

// holdProposalKeys stores the keys a result or a reissue carries at this site,
// in the caller's transaction. A blank key leaves the one held untouched, as
// the column write did.
func holdProposalKeys(ctx context.Context, tx *sqlx.Tx, id, setupKey, handsetKey string) error {
	if setupKey == "" && handsetKey == "" {
		return nil
	}
	if _, err := tx.ExecContext(ctx, `
		INSERT INTO onboard_proposal_keys (proposal_id, setup_key, handset_key) VALUES ($1, $2, $3)
		ON CONFLICT (proposal_id) DO UPDATE SET
		  setup_key   = CASE WHEN EXCLUDED.setup_key   <> '' THEN EXCLUDED.setup_key   ELSE onboard_proposal_keys.setup_key   END,
		  handset_key = CASE WHEN EXCLUDED.handset_key <> '' THEN EXCLUDED.handset_key ELSE onboard_proposal_keys.handset_key END`,
		id, setupKey, handsetKey); err != nil {
		return fmt.Errorf("hold proposal keys: %w", err)
	}
	return nil
}

// applyLocalKeys gives each proposal the keys this site holds for it. A
// proposal this site holds no keys for keeps what its row carries: empty with
// the table, the keys themselves on a database below version 10.
func (s *Store) applyLocalKeys(ctx context.Context, q sqlx.QueryerContext, ps []Proposal) error {
	if !s.localProposalKeys || len(ps) == 0 {
		return nil
	}
	ids := make([]string, len(ps))
	for i, p := range ps {
		ids[i] = p.ID
	}
	var held []struct {
		ID      string `db:"proposal_id"`
		Setup   string `db:"setup_key"`
		Handset string `db:"handset_key"`
	}
	if err := sqlx.SelectContext(ctx, q, &held,
		`SELECT proposal_id, setup_key, handset_key FROM onboard_proposal_keys WHERE proposal_id = ANY($1)`, ids); err != nil {
		return fmt.Errorf("read proposal keys: %w", err)
	}
	byID := make(map[string]int, len(held))
	for i, h := range held {
		byID[h.ID] = i
	}
	for i := range ps {
		if j, ok := byID[ps[i].ID]; ok {
			ps[i].SetupKey, ps[i].HandsetKey = held[j].Setup, held[j].Handset
		}
	}
	return nil
}
