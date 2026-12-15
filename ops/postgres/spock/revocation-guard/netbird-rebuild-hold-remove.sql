-- Removes the rebuild holds of netbird.sql (ledger kind
-- netbird.rebuild_hold) at one site, before that site's guard is rolled back
-- to a copy of netbird.sql without them. Roll back every site: run this at
-- each, then install the older copy at each. The ledger keeps every event; a
-- peer held when the older copy is installed stays out of its groups until
-- it is put back through the API. An older copy cannot act on the kind: a
-- netbird.rebuild_hold row that reaches a rolled-back site later is refused
-- there.
-- Idempotent.
BEGIN;
SET LOCAL lock_timeout = '5s';
DROP FUNCTION IF EXISTS goat_netbird_rebuild_hold(text, text[], text, text);
DROP FUNCTION IF EXISTS goat_netbird_rebuild_release(text, text);
-- Peers read this to learn which kinds this site accepts: without it they
-- count this site as accepting no staged kind, and stop recording them.
DROP FUNCTION IF EXISTS goat_revocation_kinds_report();
DO $$
BEGIN
  IF to_regclass('public.goat_revocation_kinds_live') IS NOT NULL THEN
    DELETE FROM public.goat_revocation_kinds_live WHERE kind = 'netbird.rebuild_hold';
  END IF;
END $$;
COMMIT;
