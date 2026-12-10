-- Schema version 8: a governance admin is removed only at the hub, with the
-- count of the org's active admins checked there (design
-- docs/design/island-mode-multi-writer.md §5.2). Before it each site checked
-- the count against its own rows, so two sites cut off from each other could
-- each remove one of an org's last two admins and leave it with none. An org
-- with no active admin anyway is listed in value_collisions for the operator.

-- Removes an active nomination: GP001 away from the hub (portal_at_hub(),
-- version 7), GP003 when it is the org's last active admin, P0002 for an
-- unknown id. A nomination that is already removed is left as it is.
CREATE FUNCTION portal_remove_govern_admin(p_id text, p_by text) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
  v_org text;
  v_status text;
  v_active integer;
BEGIN
  IF NOT portal_at_hub() THEN
    RAISE EXCEPTION USING ERRCODE = 'GP001',
      MESSAGE = format('govern admins are removed only at the hub (%s); this portal is at %s',
                       coalesce(portal_hub_site(), 'goat.hub_site unset'), portal_site()),
      HINT = 'remove the nomination at the hub';
  END IF;
  SELECT org, status INTO v_org, v_status FROM govern_admins WHERE id = p_id FOR UPDATE;
  IF NOT FOUND THEN
    RAISE EXCEPTION USING ERRCODE = 'P0002', MESSAGE = format('govern admin %s not found', p_id);
  END IF;
  IF v_status <> 'active' THEN
    RETURN;
  END IF;
  -- Lock the org's active rows so two removals at the hub cannot both pass.
  PERFORM 1 FROM govern_admins WHERE org = v_org AND status = 'active' FOR UPDATE;
  SELECT count(*) INTO v_active FROM govern_admins WHERE org = v_org AND status = 'active';
  IF v_active <= 1 THEN
    RAISE EXCEPTION USING ERRCODE = 'GP003',
      MESSAGE = format('%s is the last active govern admin of %s', p_id, v_org);
  END IF;
  UPDATE govern_admins SET status = 'removed', removed_at = extract(epoch FROM now())::bigint, removed_by = p_by
   WHERE id = p_id AND status = 'active';
END $$;

-- value_collisions (version 5) also lists an org with no active govern admin.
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
