-- Removes the subject revocations of netbird.sql (ledger kind
-- netbird.subject) at one site, before that site's guard is rolled back to a
-- copy of netbird.sql without them. Roll back every site: run this at each,
-- then install the older copy at each. The ledger keeps every event. An
-- older copy cannot act on the kind: a netbird.subject row that reaches a
-- rolled-back site later (from a peer not yet rolled back, or by history
-- import) is refused there.
-- Idempotent.
BEGIN;
SET LOCAL lock_timeout = '5s';
DROP TRIGGER IF EXISTS goat_guard_subject ON public.setup_keys;
DROP TRIGGER IF EXISTS goat_guard_subject ON public.peers;
-- Peers read this to learn which kinds this site accepts: without it they
-- count this site as accepting no staged kind, and stop recording them.
DROP FUNCTION IF EXISTS goat_revocation_kinds_report();
-- The portal's machine recording step stands on the kind.
DROP FUNCTION IF EXISTS goat_revoke_netbird_machine(text, text);
DROP FUNCTION IF EXISTS goat_netbird_machine_revoked(text);
DO $$
BEGIN
  IF to_regclass('public.goat_revocation_kinds_live') IS NOT NULL THEN
    DELETE FROM public.goat_revocation_kinds_live WHERE kind = 'netbird.subject';
  END IF;
END $$;
COMMIT;
