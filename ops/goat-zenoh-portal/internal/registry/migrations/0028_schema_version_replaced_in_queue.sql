-- Schema version 28: a schema version two sites uploaded with different bytes
-- is in the resolution queue (design island-mode-multi-writer.md §5 B4).
--
-- topic_schemas.id is derived from (topic_id, version) (version 5), so two
-- sites that each upload one version while cut off write one id. On heal
-- Spock keeps one row by last write and records the other in
-- spock.resolutions as insert_exists, the rows as JSON: every site then holds
-- the bytes kept, and the other upload is gone from both. value_collisions
-- now lists each such resolution whose two rows' sha256 differ, with the
-- sha256 kept and the one replaced; the replaced bytes are uploaded again as
-- a new version. Two uploads of the same bytes replace nothing and are not
-- listed.

CREATE FUNCTION portal_schema_version_collisions()
RETURNS TABLE (kind text, table_name text, value text, detail text, remote_origin text, logged_at timestamptz)
LANGUAGE plpgsql STABLE AS $$
DECLARE
  -- The registry's schema is the one this function is in: with its
  -- search_path fixed, current_schema() here is pg_catalog.
  reg_schema text := (SELECT n.nspname FROM pg_catalog.pg_proc p
                        JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace
                       WHERE p.oid = 'portal_schema_version_collisions()'::regprocedure);
BEGIN
  IF to_regclass('spock.resolutions') IS NULL THEN
    RETURN;
  END IF;
  RETURN QUERY EXECUTE $q$
    WITH r AS (
      SELECT x.local_tuple::jsonb AS l, x.remote_tuple::jsonb AS rm,
             x.conflict_resolution::text AS how, x.remote_origin::text AS origin, x.log_time AS at
        FROM spock.resolutions x
       WHERE x.conflict_type::text = 'insert_exists'
         AND x.relname IN ('topic_schemas', $1 || '.topic_schemas')
         AND x.local_tuple IS JSON OBJECT AND x.remote_tuple IS JSON OBJECT)
    SELECT 'collision'::text, 'topic_schemas'::text,
           (r.rm ->> 'topic_id') || ',' || (r.rm ->> 'version'),
           format('version %s uploaded at two sites with different bytes: sha256 %s kept, %s replaced; upload the replaced bytes as a new version',
                  r.rm ->> 'version',
                  CASE WHEN r.how = 'keep_local' THEN r.l ->> 'sha256' ELSE r.rm ->> 'sha256' END,
                  CASE WHEN r.how = 'keep_local' THEN r.rm ->> 'sha256' ELSE r.l ->> 'sha256' END),
           r.origin, r.at
      FROM r
     WHERE (r.l ->> 'sha256') IS DISTINCT FROM (r.rm ->> 'sha256')
  $q$ USING reg_schema;
END $$;

DO $$
BEGIN
  EXECUTE format('ALTER FUNCTION portal_schema_version_collisions() SET search_path = pg_catalog, %I, pg_temp', current_schema());
END $$;

CREATE OR REPLACE VIEW value_collisions AS
  SELECT * FROM portal_value_collisions()
  UNION ALL
  SELECT * FROM portal_org_prefix_collisions()
  UNION ALL
  SELECT * FROM portal_schema_version_collisions();
