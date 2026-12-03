-- Removes the role caps of netbird.sql (ledger kinds netbird.user.role*) at
-- one site, before that site's guard is rolled back to a copy of netbird.sql
-- without them. Roll back every site: run this at each, then install the
-- older copy at each. The ledger keeps every event. An older copy cannot act
-- on these kinds: its re-apply raises on a role-kind row, so a role-kind row
-- that reaches a rolled-back site later (from a peer not yet rolled back, or
-- by history import) is refused there, and goat_revocation_sweep() raises
-- while such rows are in the ledger.
-- Idempotent.
BEGIN;
SET LOCAL lock_timeout = '5s';
DROP TRIGGER IF EXISTS goat_capture_role ON public.users;
DROP TRIGGER IF EXISTS goat_guard_role ON public.users;
-- Peers read this to learn which kinds this site accepts: without it they
-- count this site as accepting no staged kind, and stop recording them.
DROP FUNCTION IF EXISTS goat_revocation_kinds_report();
DO $$
BEGIN
  IF to_regclass('public.goat_revocation_kinds_live') IS NOT NULL THEN
    DELETE FROM public.goat_revocation_kinds_live WHERE kind LIKE 'netbird.user.role%';
  END IF;
END $$;
COMMIT;
