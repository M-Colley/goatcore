-- Removes the consent-end revocations of hydra.sql (ledger kind
-- hydra.consent) at one site, before that site's guard is rolled back to a
-- copy of hydra.sql without them, or removed. Roll back every site: run this
-- at each, then install the older copy at each. The ledger keeps every
-- event. A row of the kind that reaches a rolled-back site later ends no
-- consent there.
-- Idempotent.
BEGIN;
SET LOCAL lock_timeout = '5s';
DO $$
BEGIN
  IF to_regclass('public.hydra_oauth2_flow') IS NOT NULL THEN
    DROP TRIGGER IF EXISTS goat_capture_consent ON public.hydra_oauth2_flow;
  END IF;
END $$;
-- Peers read this to learn which kinds this site accepts: without it they
-- count this site as accepting no staged kind, and stop recording them.
DROP FUNCTION IF EXISTS goat_revocation_kinds_report();
DO $$
BEGIN
  IF to_regclass('public.goat_revocation_kinds_live') IS NOT NULL THEN
    DELETE FROM public.goat_revocation_kinds_live WHERE kind = 'hydra.consent';
  END IF;
END $$;
COMMIT;
