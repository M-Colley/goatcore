package orgstore

// valueCollisionsSQL is migration version 3, applied only by a store opened
// with a site (design island-mode-multi-writer.md §3.1, class 4: unique by
// value). It adds the value_collisions view, the resolution queue's input for
// the org registry.
//
// An org's slug is the primary key of orgs, and an alias the primary key of
// org_aliases (inventory C31, C34). Two sites that register one slug while
// cut off each write a row; on heal Spock keeps one by last write and records
// the other in spock.resolutions as insert_exists, the row as JSON. The view
// lists each such resolution with the slug or alias, so the operator decides
// by org merge whose facts stay. It also lists a unique violation Spock logged in
// spock.exception_log for a table of this store, as the portal registry's
// view does.
const valueCollisionsSQL = `
CREATE OR REPLACE FUNCTION orgs_value_collisions()
RETURNS TABLE (kind text, table_name text, value text, detail text, remote_origin text, logged_at timestamptz)
LANGUAGE plpgsql STABLE AS $$
BEGIN
  IF to_regclass('spock.resolutions') IS NOT NULL THEN
    RETURN QUERY EXECUTE $q$
      SELECT 'collision'::text, t.tbl,
             CASE WHEN r.remote_tuple IS JSON OBJECT THEN r.remote_tuple::jsonb ->> t.col END,
             r.conflict_type, r.remote_origin::text, r.log_time
        FROM spock.resolutions r
        JOIN (VALUES ('orgs', 'id'), ('org_aliases', 'alias')) AS t(tbl, col)
          ON t.tbl = regexp_replace(r.relname, '^.*\.', '')
       WHERE r.conflict_type = 'insert_exists'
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

CREATE OR REPLACE VIEW value_collisions AS SELECT * FROM orgs_value_collisions();
`
