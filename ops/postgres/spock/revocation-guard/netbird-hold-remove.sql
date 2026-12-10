-- Removes the holds of netbird.sql (ledger kind
-- netbird.hold) at one site, before that site's guard is rolled back to a
-- copy of netbird.sql without them. Roll back every site: run this at each,
-- then install the older copy at each. The ledger keeps every event. An
-- older copy cannot act on the kind: a netbird.hold row that reaches a
-- rolled-back site later (from a peer not yet rolled back, or by history
-- import) is refused there.
-- Idempotent.
BEGIN;
SET LOCAL lock_timeout = '5s';
DO $$
BEGIN
  IF to_regclass('public.group_peers') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS goat_guard_hold ON public.group_peers;
    DROP TRIGGER IF EXISTS goat_guard_hold_keep ON public.group_peers;
  END IF;
END $$;
-- Peers read this to learn which kinds this site accepts: without it they
-- count this site as accepting no staged kind, and stop recording them.
DROP FUNCTION IF EXISTS goat_revocation_kinds_report();
DO $$
BEGIN
  IF to_regclass('public.goat_revocation_kinds_live') IS NOT NULL THEN
    DELETE FROM public.goat_revocation_kinds_live WHERE kind = 'netbird.hold';
  END IF;
END $$;
COMMIT;
