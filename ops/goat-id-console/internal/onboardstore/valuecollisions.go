package onboardstore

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
//   - collision: a unique violation Spock logged in spock.exception_log for a
//     table of this store, with the value of the index that refused it, as
//     the portal registry's view reads it.
//
// The operator_keys_live index goes because a unique index that is not the
// primary key refuses the second site's row on arrival, and the two sites
// then hold different rows for good (design §3.1: each secondary unique index
// becomes the primary key or is removed).
const valueCollisionsSQL = `
DROP INDEX IF EXISTS operator_keys_live;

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

CREATE OR REPLACE VIEW value_collisions AS SELECT * FROM onboard_value_collisions();
`
