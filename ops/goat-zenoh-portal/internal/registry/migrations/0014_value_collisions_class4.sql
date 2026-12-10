-- Registry schema version 14: the resolution queue lists more class 4 values
-- (design island-mode-multi-writer.md §3.1, class 4: unique by value).
--
-- value_collisions (version 9) also lists, one row each:
--   - an alias held by more than one live slot (inventory row P1);
--   - a custodian whose machines exceed the grant's quota (rule X3,
--     inventory row P9).
-- Each is a value two sites can each take once while cut off; the queue
-- shows it to the operator, and nothing is undone.
--
-- The unique violations Spock logged in spock.exception_log are read for the
-- schema the function is in, not current_schema(): with the function's
-- search_path fixed below, current_schema() would be pg_catalog and match none.

CREATE OR REPLACE FUNCTION portal_value_collisions()
RETURNS TABLE (kind text, table_name text, value text, detail text, remote_origin text, logged_at timestamptz)
LANGUAGE plpgsql STABLE AS $$
DECLARE
  -- The registry's schema is the one this function is in: with its
  -- search_path fixed, current_schema() here is pg_catalog.
  reg_schema text := (SELECT n.nspname FROM pg_catalog.pg_proc p
                        JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace
                       WHERE p.oid = 'portal_value_collisions()'::regprocedure);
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
  -- An alias held by more than one live slot: each site, cut off, saw no
  -- live slot for it and claimed one (ADR 1039: one alias, one live slot).
  RETURN QUERY
  SELECT 'invariant'::text, 'slots'::text, s.assigned_to::text,
         format('%s live slots', count(*)), ''::text, NULL::timestamptz
    FROM slots s
   WHERE s.assigned_to IS NOT NULL AND s.revoked_at IS NULL
   GROUP BY s.assigned_to HAVING count(*) > 1;
  -- A custodian whose machines exceed the grant's quota: each site's quota
  -- check passed on its own rows. Counted as MachineQuotaFor counts them:
  -- live enrolled machines, and quarantined slots (a leaf issued for the
  -- custodian, unexpired, on a slot no longer assigned). Nothing is undone.
  RETURN QUERY
  SELECT 'invariant'::text, 'machine_grants'::text, g.custodian::text,
         format('%s machines on a quota of %s', u.n, g.quota), ''::text, NULL::timestamptz
    FROM machine_grants g
    CROSS JOIN LATERAL (
      SELECT (SELECT count(*) FROM slots s WHERE s.enrolled_by = g.custodian AND s.revoked_at IS NULL)
           + (SELECT count(DISTINCT l.slot_id) FROM slot_leaves l JOIN slots s ON s.slot_id = l.slot_id
               WHERE l.issued_for_custodian = g.custodian
                 AND l.not_after > extract(epoch FROM now())::bigint AND s.assigned_to IS NULL) AS n) u
   WHERE u.n > g.quota;
  IF to_regclass('spock.exception_log') IS NULL THEN
    RETURN;
  END IF;
  RETURN QUERY EXECUTE $q$
    WITH e AS (
      SELECT x.table_name::text AS tbl, x.remote_new_tup AS tup, x.remote_origin::text AS origin,
             x.retry_errored_at AS at, x.error_message AS msg,
             substring(x.error_message FROM 'unique constraint "([^"]+)"') AS con
        FROM spock.exception_log x
       WHERE x.table_schema = $1 AND x.error_message LIKE '%23505%')
    SELECT 'collision'::text, e.tbl, (
             SELECT string_agg(t->>'value', ',' ORDER BY k.ord)
               FROM pg_class ic JOIN pg_index i ON i.indexrelid = ic.oid
               CROSS JOIN LATERAL unnest(i.indkey) WITH ORDINALITY AS k(attnum, ord)
               JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = k.attnum
               JOIN LATERAL jsonb_array_elements(e.tup) t ON t->>'attname' = a.attname
              WHERE ic.relname = e.con
                AND ic.relnamespace = (SELECT n.oid FROM pg_namespace n WHERE n.nspname = $1)),
           e.con, e.origin, e.at
      FROM e
  $q$ USING reg_schema;
END $$;

-- The function resolves every name through pg_catalog, the registry's schema
-- and then pg_temp, whatever search_path the caller has.
DO $$
BEGIN
  EXECUTE format('ALTER FUNCTION portal_value_collisions() SET search_path = pg_catalog, %I, pg_temp', current_schema());
END $$;
