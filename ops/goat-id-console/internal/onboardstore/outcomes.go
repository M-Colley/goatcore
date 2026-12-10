package onboardstore

import (
	"context"
	"fmt"

	"github.com/jmoiron/sqlx"
)

// actionOutcomesSQL is migration version 6, applied only by a store opened
// with a site (inventory C17). Whether outcomes are kept apart from the action
// row is decided by the database, not the console's site: a console that
// opens a database holding the table reads and writes through it
// (openActionOutcomes). A release of a hold has one action row at
// every site, its id derived from the hold (HoldActionID), and a site that
// asks for a release while cut off from one that has finished it writes that
// same row; last write wins at heal keeps one site's copy of the row. So the
// outcome of a release is not a change to the action row: it is a row of its
// own here, keyed by the action and the site whose runner carried it out, and
// insert-only, so heal can add an outcome and never change or remove one.
// The action reads its status, result, error and finish time from its
// outcome when it has one (onboard_actions_effective), and a claim and the
// stale-claim requeue pass over an action that has one.
//
// An UPDATE is refused except the one Spock's apply makes to a row (the
// session in replica mode, the key unchanged), and a DELETE is refused. The
// trigger fires ALWAYS, also for a change replication applies.
const actionOutcomesSQL = `
CREATE TABLE IF NOT EXISTS onboard_action_outcomes (
    action_id   TEXT COLLATE "C" NOT NULL,
    site        TEXT COLLATE "C" NOT NULL,
    status      TEXT COLLATE "C" NOT NULL CHECK (status IN ('done', 'failed')),
    result_json TEXT COLLATE "C" NOT NULL DEFAULT '{}',
    error       TEXT COLLATE "C" NOT NULL DEFAULT '',
    finished_by TEXT COLLATE "C" NOT NULL DEFAULT '',
    finished_at BIGINT NOT NULL,
    PRIMARY KEY (action_id, site)
);

CREATE OR REPLACE FUNCTION onboard_action_outcomes_immutable() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'UPDATE'
     AND current_setting('session_replication_role') = 'replica'
     AND (NEW.action_id, NEW.site) IS NOT DISTINCT FROM (OLD.action_id, OLD.site) THEN
    RETURN NEW;
  END IF;
  RAISE EXCEPTION '% is insert-only: % refused', TG_TABLE_NAME, TG_OP;
END $$;
CREATE OR REPLACE TRIGGER onboard_action_outcomes_immutable BEFORE UPDATE OR DELETE ON onboard_action_outcomes
  FOR EACH ROW EXECUTE FUNCTION onboard_action_outcomes_immutable();
ALTER TABLE onboard_action_outcomes ENABLE ALWAYS TRIGGER onboard_action_outcomes_immutable;
`

// actionsViewSQL makes onboard_actions_effective over the table as it stands,
// so a column the table gained since the last Open is in the view. An action
// with an outcome reads its status, result, error and finish time from it,
// and holds no claim token; where two sites' runners each carried a release
// out while cut off, a done outcome is read before a failed one, then the
// earlier, then by site.
const actionsViewSQL = `
DO $$
DECLARE
  cols text;
BEGIN
  SELECT string_agg(CASE a.attname
           WHEN 'status' THEN 'coalesce(o.status, a.status) AS status'
           WHEN 'result_json' THEN 'coalesce(o.result_json, a.result_json) AS result_json'
           WHEN 'error' THEN 'coalesce(o.error, a.error) AS error'
           WHEN 'finished_at' THEN 'coalesce(o.finished_at, a.finished_at) AS finished_at'
           WHEN 'claim_token' THEN 'CASE WHEN o.status IS NULL THEN a.claim_token ELSE ''''::text COLLATE "C" END AS claim_token'
           ELSE format('a.%I', a.attname) END, ', ' ORDER BY a.attnum)
    INTO cols
    FROM pg_attribute a
   WHERE a.attrelid = 'onboard_actions'::regclass AND a.attnum > 0 AND NOT a.attisdropped;
  EXECUTE 'DROP VIEW IF EXISTS onboard_actions_effective';
  EXECUTE 'CREATE VIEW onboard_actions_effective AS SELECT ' || cols || ' FROM onboard_actions a'
       || ' LEFT JOIN LATERAL (SELECT x.status, x.result_json, x.error, x.finished_at FROM onboard_action_outcomes x'
       || ' WHERE x.action_id = a.id ORDER BY (x.status = ''done'') DESC, x.finished_at, x.site LIMIT 1) o ON true';
END $$;
`

// actionsViewLock serializes the view's remaking between consoles that open
// one database at once.
const actionsViewLock = 0x676f61746f75746b // "goatoutk"

// openActionOutcomes reports whether the database holds onboard_action_outcomes,
// and when it does, makes onboard_actions_effective over the table as it
// stands. The database decides, not this console's site, as for the ledger.
func openActionOutcomes(ctx context.Context, db *sqlx.DB) (bool, error) {
	var present bool
	if err := db.GetContext(ctx, &present, `SELECT to_regclass('onboard_action_outcomes') IS NOT NULL`); err != nil {
		return false, fmt.Errorf("look up onboard_action_outcomes: %w", err)
	}
	if !present {
		return false, nil
	}
	tx, err := db.BeginTxx(ctx, nil)
	if err != nil {
		return false, fmt.Errorf("actions view: %w", err)
	}
	defer func() { _ = tx.Rollback() }()
	if _, err := tx.ExecContext(ctx, `SELECT pg_advisory_xact_lock($1)`, int64(actionsViewLock)); err != nil {
		return false, fmt.Errorf("actions view: %w", err)
	}
	if _, err := tx.ExecContext(ctx, actionsViewSQL); err != nil {
		return false, fmt.Errorf("actions view: %w", err)
	}
	if err := tx.Commit(); err != nil {
		return false, fmt.Errorf("actions view: %w", err)
	}
	return true, nil
}

// actionsView is the relation actions are read from: the effective view where
// outcomes are kept apart from the action row, else the table.
func (s *Store) actionsView() string {
	if s.outcomes {
		return "onboard_actions_effective"
	}
	return "onboard_actions"
}

// noOutcome is the condition, on an onboard_actions row aliased alias, that the
// action has no outcome; empty where outcomes are not kept apart.
func (s *Store) noOutcome(alias string) string {
	if !s.outcomes {
		return ""
	}
	return ` AND NOT EXISTS (SELECT 1 FROM onboard_action_outcomes x WHERE x.action_id = ` + alias + `.id)`
}
