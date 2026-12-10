-- Removes the rebuild holds of kratos.sql (ledger kind
-- kratos.identity.rebuild_hold) at one site, before that site's guard is
-- rolled back to a copy of kratos.sql without them. Roll back every site:
-- run this at each, then install the older copy at each. The ledger keeps
-- every event; an identity held when the older copy is installed stays
-- inactive until it is set active through the admin API. An older copy
-- cannot act on the kind: its re-apply raises on such a row, so one that
-- reaches a rolled-back site later is refused there.
-- Idempotent.
BEGIN;
SET LOCAL lock_timeout = '5s';
DROP FUNCTION IF EXISTS goat_rebuild_hold_identity(uuid, text);
DROP FUNCTION IF EXISTS goat_rebuild_release_identity(uuid, text);
-- Peers read this to learn which kinds this site accepts: without it they
-- count this site as accepting no staged kind, and stop recording them.
DROP FUNCTION IF EXISTS goat_revocation_kinds_report();
DO $$
BEGIN
  IF to_regclass('public.goat_revocation_kinds_live') IS NOT NULL THEN
    DELETE FROM public.goat_revocation_kinds_live WHERE kind = 'kratos.identity.rebuild_hold';
  END IF;
END $$;
COMMIT;
