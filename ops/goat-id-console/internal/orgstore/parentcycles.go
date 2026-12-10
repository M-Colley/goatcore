package orgstore

// parentCyclesSQL is migration version 4, applied only by a store opened with
// a site (design island-mode-multi-writer.md §3.1, rule X3: an invariant
// across rows, checked at write time and listed in the resolution queue).
//
// SetParent refuses an edge that closes a loop, walking the edges this site
// holds. Two sites cut off from each other can each add one edge of a loop
// that neither site sees whole: A makes Y the parent of X while B makes X the
// parent of Y. Two things follow, and this version handles both.
//
//   - org_parent_edges.id was an identity column, so the two sites gave their
//     edges the same next number, and on heal Spock kept one edge and dropped
//     the other. The id now defaults to a random 63-bit number, so edges made
//     at different sites never share an id. The column stays an integer, so
//     store-migrate export still copies it to SQLite unchanged.
//   - Both edges are kept, never undone automatically. value_collisions lists
//     each loop of open edges once, as an invariant row whose value is the
//     loop's lowest org id and whose detail names every org in it, so an
//     operator breaks the loop by clearing or moving one parent.
const parentCyclesSQL = `
ALTER TABLE org_parent_edges ALTER COLUMN id DROP IDENTITY IF EXISTS;
ALTER TABLE org_parent_edges ALTER COLUMN id SET DEFAULT (floor(random() * 9e18) + 1)::bigint;

CREATE OR REPLACE FUNCTION orgs_value_collisions()
RETURNS TABLE (kind text, table_name text, value text, detail text, remote_origin text, logged_at timestamptz)
LANGUAGE plpgsql STABLE AS $$
BEGIN
  RETURN QUERY
  WITH RECURSIVE e AS (
    SELECT p.org_id::text AS org_id, p.parent_id::text AS parent_id
      FROM org_parent_edges p WHERE p.valid_to IS NULL),
  walk(start, cur, path) AS (
    SELECT e.org_id, e.parent_id, ARRAY[e.org_id] FROM e
    UNION ALL
    SELECT w.start, e.parent_id, w.path || w.cur
      FROM walk w JOIN e ON e.org_id = w.cur
     WHERE w.cur <> w.start AND w.cur <> ALL (w.path) AND cardinality(w.path) < 64),
  loops AS (
    SELECT DISTINCT (SELECT array_agg(m ORDER BY m) FROM unnest(w.path) AS m) AS members
      FROM walk w WHERE w.cur = w.start)
  SELECT 'invariant'::text, 'org_parent_edges'::text, l.members[1],
         format('parent cycle: %s', array_to_string(l.members, ' ')), ''::text, NULL::timestamptz
    FROM loops l;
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
`
