package onboardstore

import (
	"context"
	"fmt"

	"github.com/jmoiron/sqlx"
)

// valueCollisionsSQL is migration version 4, applied only by a store opened
// with a site (design island-mode-multi-writer.md §3.1, class 4: unique by
// value). It adds the value_collisions view, the resolution queue's input for
// this store, and replaces the unique index on live operator keys with the
// check RequestOperatorKey makes under a lock.
//
// The view lists three things, one row each:
//
//   - invariant: a value two sites can each take once while cut off, read
//     from the replicated rows: more than one live proposal for one email
//     (inventory C1, C3), more than one live operator key for one person and
//     goatnet (C26). The value is the email, or the handle.
//   - collision: an ssh key row both sites wrote under its derived id
//     (SSHKeyID, inventory C23), which Spock resolved as insert_exists and
//     recorded in spock.resolutions, the row as JSON. The value is the handle.
//   - collision: an admin invite (admin_invites, inventory C39) two sites
//     each accepted while cut off: each created an identity. Each accept is
//     an admin_invite_uses row keyed by invite and site, which replicates, so
//     every site lists the invite once both uses are there. The value is the
//     invite's id.
//   - collision: an admin invite one site accepted while another revoked it,
//     cut off (inventory C40). The ledger makes the invite revoked at every
//     site; the identity the accept created stays, and is listed for an admin
//     to review, one row per accept, naming its site and address. The value
//     is the invite's id.
//   - collision: a unique violation Spock logged in spock.exception_log for a
//     table of this store, with the value of the index that refused it, as
//     the portal registry's view reads it.
//
// The operator_keys_live index goes because a unique index that is not the
// primary key refuses the second site's row on arrival, and the two sites
// then hold different rows for good (design §3.1: each secondary unique index
// becomes the primary key or is removed).
//
// The function is remade by every Open of a database that has it
// (openValueCollisions), so a database migrated before a branch was added
// lists what the current one lists.
const valueCollisionsSQL = `
DROP INDEX IF EXISTS operator_keys_live;
` + valueCollisionsFuncSQL + `
CREATE OR REPLACE VIEW value_collisions AS SELECT * FROM onboard_value_collisions();
`

const valueCollisionsFuncSQL = `
CREATE OR REPLACE FUNCTION onboard_value_collisions()
RETURNS TABLE (kind text, table_name text, value text, detail text, remote_origin text, logged_at timestamptz)
LANGUAGE plpgsql STABLE AS $$
BEGIN
  RETURN QUERY
  SELECT 'invariant'::text, 'onboard_proposals'::text, lower(p.email)::text,
         format('%s live proposals', count(*)), ''::text, NULL::timestamptz
    FROM onboard_proposals p
   WHERE p.email <> '' AND p.status NOT IN ('rejected', 'failed', 'offboarded')
   GROUP BY lower(p.email) HAVING count(*) > 1;
  RETURN QUERY
  SELECT 'invariant'::text, 'operator_keys'::text, k.handle::text,
         format('%s live operator keys on %s', count(*), k.env), ''::text, NULL::timestamptz
    FROM operator_keys k
   WHERE k.status IN ('requested', 'active')
   GROUP BY k.handle, k.env HAVING count(*) > 1;
  IF to_regclass('admin_invite_uses') IS NOT NULL THEN
    RETURN QUERY EXECUTE $q$
      SELECT 'collision'::text, 'admin_invites'::text, u.invite_id::text,
             'accepted at two sites'::text, ''::text, to_timestamp(max(u.used_at))
        FROM admin_invite_uses u
       GROUP BY u.invite_id HAVING count(*) > 1
    $q$;
  END IF;
  IF to_regclass('admin_invite_uses') IS NOT NULL
     AND to_regprocedure('goat_revoked(text,text)') IS NOT NULL THEN
    RETURN QUERY EXECUTE $q$
      SELECT 'collision'::text, 'admin_invites'::text, u.invite_id::text,
             format('accepted at %s by %s; the invite is revoked', u.site, u.used_by_email),
             ''::text, to_timestamp(u.used_at)
        FROM admin_invite_uses u
       WHERE goat_revoked('console.invite', u.invite_id)
    $q$;
  END IF;
  IF to_regclass('spock.resolutions') IS NOT NULL THEN
    RETURN QUERY EXECUTE $q$
      SELECT 'collision'::text, 'ssh_keys'::text,
             CASE WHEN r.remote_tuple IS JSON OBJECT THEN r.remote_tuple::jsonb ->> 'handle' END,
             r.conflict_type, r.remote_origin::text, r.log_time
        FROM spock.resolutions r
       WHERE regexp_replace(r.relname, '^.*\.', '') = 'ssh_keys' AND r.conflict_type = 'insert_exists'
    $q$;
  END IF;
  IF to_regclass('spock.exception_log') IS NOT NULL THEN
    RETURN QUERY EXECUTE $q$
      WITH e AS (
        SELECT x.table_name::text AS tbl, x.remote_new_tup AS tup, x.remote_origin::text AS origin,
               x.retry_errored_at AS at,
               substring(x.error_message FROM 'unique constraint "([^"]+)"') AS con
          FROM spock.exception_log x
         WHERE x.table_schema = current_schema() AND x.error_message LIKE '%23505%')
      SELECT 'collision'::text, e.tbl, (
               SELECT string_agg(t->>'value', ',' ORDER BY k.ord)
                 FROM pg_class ic JOIN pg_index i ON i.indexrelid = ic.oid
                 CROSS JOIN LATERAL unnest(i.indkey) WITH ORDINALITY AS k(attnum, ord)
                 JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = k.attnum
                 JOIN LATERAL jsonb_array_elements(e.tup) t ON t->>'attname' = a.attname
                WHERE ic.relname = e.con AND ic.relnamespace = current_schema()::regnamespace),
             e.con, e.origin, e.at
        FROM e
    $q$;
  END IF;
END $$;
`

// valueCollisionsLock serializes the function's remaking between consoles
// that open the store at once.
const valueCollisionsLock = 0x676f617476616c63 // "goatvalc"

// openValueCollisions remakes onboard_value_collisions where the database
// has it (schema version 4, a console with a site).
func openValueCollisions(ctx context.Context, db *sqlx.DB) error {
	var present bool
	if err := db.GetContext(ctx, &present, `SELECT to_regprocedure('onboard_value_collisions()') IS NOT NULL`); err != nil {
		return fmt.Errorf("look up onboard_value_collisions: %w", err)
	}
	if !present {
		return nil
	}
	tx, err := db.BeginTxx(ctx, nil)
	if err != nil {
		return fmt.Errorf("value collisions: %w", err)
	}
	defer func() { _ = tx.Rollback() }()
	if _, err := tx.ExecContext(ctx, `SELECT pg_advisory_xact_lock($1)`, int64(valueCollisionsLock)); err != nil {
		return fmt.Errorf("value collisions: %w", err)
	}
	if _, err := tx.ExecContext(ctx, valueCollisionsFuncSQL); err != nil {
		return fmt.Errorf("value collisions: %w", err)
	}
	return tx.Commit()
}
