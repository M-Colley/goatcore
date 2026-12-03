-- Schema version 9: a probation hold is restrictive state, so two sites
-- holding the same entity keep both holds (design
-- docs/design/island-mode-multi-writer.md §5.2). Before it the open-hold unique
-- index allowed one open hold per ref everywhere: at heal each site refused
-- the other's hold and Spock discarded it, so the sites kept different holds.
-- Now one open hold per ref per site; the entity is on probation while any
-- hold is open, and value_collisions lists an entity with more than one open
-- hold for the operator to close all but one.

ALTER TABLE probation ADD COLUMN held_site TEXT COLLATE "C" NOT NULL DEFAULT '';

-- The site that made the hold. Spock's apply fires no ordinary trigger, so a
-- hold arriving from another site keeps the site that made it.
CREATE FUNCTION portal_probation_held_site() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.held_site = '' THEN
    NEW.held_site := portal_site();
  END IF;
  RETURN NEW;
END $$;

CREATE TRIGGER probation_held_site BEFORE INSERT ON probation
  FOR EACH ROW EXECUTE FUNCTION portal_probation_held_site();

DROP INDEX IF EXISTS probation_ref_open_idx;
CREATE UNIQUE INDEX probation_ref_site_open_idx ON probation(ref, held_site) WHERE disposition = 'probation';

-- value_collisions (version 8) also lists an entity with more than one open hold.
CREATE OR REPLACE FUNCTION portal_value_collisions()
RETURNS TABLE (kind text, table_name text, value text, detail text, remote_origin text, logged_at timestamptz)
LANGUAGE plpgsql STABLE AS $$
BEGIN
  RETURN QUERY
  SELECT 'invariant'::text, 'vendor_api_keys'::text, v.prefix::text,
         format('%s live API keys', count(*)), ''::text, NULL::timestamptz
    FROM vendors v JOIN vendor_api_keys k ON k.vendor_id = v.id
   WHERE portal_api_key_live(k.id)
   GROUP BY v.prefix HAVING count(*) > 1;
  -- An org whose govern admins are all removed: removal is made only at the
  -- hub from version 8, so this is left only by rows from before it or a
  -- restore.
  RETURN QUERY
  SELECT 'invariant'::text, 'govern_admins'::text, g.org::text,
         'no active govern admin'::text, ''::text, NULL::timestamptz
    FROM govern_admins g
   GROUP BY g.org HAVING count(*) FILTER (WHERE g.status = 'active') = 0;
  -- An entity held at more than one site: every hold stays in force; the
  -- operator closes all but one, each with a record.
  RETURN QUERY
  SELECT 'invariant'::text, 'probation'::text, p.ref::text,
         format('%s open holds (%s); close all but one with a record', count(*),
                string_agg(nullif(p.held_site, ''), ', ' ORDER BY p.held_site)),
         ''::text, NULL::timestamptz
    FROM probation p WHERE p.disposition = 'probation'
   GROUP BY p.ref HAVING count(*) > 1;
  IF to_regclass('spock.exception_log') IS NULL THEN
    RETURN;
  END IF;
  RETURN QUERY EXECUTE $q$
    WITH e AS (
      SELECT x.table_name::text AS tbl, x.remote_new_tup AS tup, x.remote_origin::text AS origin,
             x.retry_errored_at AS at, x.error_message AS msg,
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
END $$;
