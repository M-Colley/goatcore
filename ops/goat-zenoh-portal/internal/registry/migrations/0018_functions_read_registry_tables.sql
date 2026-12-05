-- Schema version 18: every registry function reads the registry's own tables,
-- whatever temporary table a session has. The portal's login may make
-- temporary tables (the start fills and the enrolment marker need them), and a
-- name that a function resolves through the caller's search_path finds a
-- temporary table of that name first. So each function in the registry's
-- schema whose search_path does not already end in pg_temp gets the one
-- versions 12 and 13 give their own: pg_catalog, the registry's schema, then
-- pg_temp. The installer refuses a registry whose functions do not all end
-- their search_path in pg_temp (files/registry-schema.sh, GB-538), so a later
-- version pins its own functions.
--
-- With pg_catalog first in a function's search_path, current_schema() inside
-- it is pg_catalog. So each function that calls current_schema() is made
-- again first, with the registry schema's name in its place:
-- portal_value_collisions() finds Spock's logged unique-key conflicts for the
-- registry's tables by that name. A later version's function names its schema
-- the same way.
DO $$
DECLARE
  f regprocedure;
  d text;
BEGIN
  FOR f IN
    SELECT p.oid::regprocedure FROM pg_catalog.pg_proc p
     WHERE p.pronamespace = current_schema()::regnamespace
       AND p.prokind IN ('f', 'p')
       AND pg_catalog.strpos(p.prosrc, 'current_schema()') > 0
  LOOP
    d := pg_catalog.pg_get_functiondef(f);
    d := pg_catalog.replace(d, 'current_schema()::regnamespace',
                            pg_catalog.format('%L::regnamespace', current_schema()));
    d := pg_catalog.replace(d, 'current_schema()', pg_catalog.format('%L', current_schema()));
    EXECUTE d;
  END LOOP;
END $$;

DO $$
DECLARE f regprocedure;
BEGIN
  FOR f IN
    SELECT p.oid::regprocedure FROM pg_catalog.pg_proc p
     WHERE p.pronamespace = current_schema()::regnamespace
       AND p.prokind IN ('f', 'p')
       AND NOT EXISTS (SELECT 1 FROM pg_catalog.unnest(coalesce(p.proconfig, '{}'::text[])) c
                        WHERE c ~ '^search_path=.*pg_temp$')
  LOOP
    EXECUTE pg_catalog.format('ALTER FUNCTION %s SET search_path = pg_catalog, %I, pg_temp', f, current_schema());
  END LOOP;
END $$;
