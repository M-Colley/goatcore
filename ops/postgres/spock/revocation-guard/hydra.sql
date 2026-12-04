-- Revocation guard, Ory Hydra database (inventory rule X11, path K14).
--
-- Hydra keeps a person's OAuth2 consents (hydra_oauth2_flow) and the tokens
-- issued under them (hydra_oauth2_access, _refresh, _code, _oidc, _pkce) at
-- each site only: ory-narrow-repset replicates hydra_client and hydra_jwk, not
-- these. So revoking a subject's consent (Hydra's admin
-- DELETE /admin/oauth2/auth/sessions/consent?subject=...) ends it at the site
-- the request reached and leaves the consents and tokens the subject holds at
-- another site valid. This file records such a revoke in a goat_revocations
-- ledger in the hydra database, of kind hydra.consent, subject the Hydra
-- subject; when the ledger row lands at a site, every consent of the subject
-- held there ends with its tokens, including one given while the sites were
-- cut off; so does an import of the event (goat_revocations_merge). A later
-- re-apply (goat_revocation_sweep) ends only consents requested up to the
-- latest revoke, compared across two clocks (the revoking database's and this
-- site's Hydra): under skew it errs toward ending a consent.
--
-- Recorded per subject: a revoke for one client is recorded as the subject's
-- and ends the subject's consents for every client at the other sites, where
-- the person consents again at the next login; at the site that revoked, only
-- what Hydra deleted ends. Recorded when the statement Hydra's consent revoke
-- sends, DELETE FROM hydra_oauth2_flow [AS hydra_oauth2_flow] WHERE ...
-- consent_challenge_id IN (...),
-- deletes a flow that held a granted consent (state 5 or 6, no consent
-- error); the text read is the client's whole statement (current_query()).
-- Hydra's janitor, which deletes flows by login_challenge, a client's delete,
-- whose cascade removes its flows, and any other statement record nothing.
--
-- Same ledger contract as kratos.sql and netbird.sql (ADR 1193): insert-only,
-- reinstatement by cancel set (goat_reinstate), staged kinds made live by
-- ory-narrow-repset once every peer's guard accepts them
-- (goat_revocation_kinds_reconcile). Rolling a site back to a guard without
-- the kind: run hydra-consent-remove.sql there first.
--
-- Idempotent. Runs after Hydra migrations have created its tables.

BEGIN;
SET LOCAL lock_timeout = '5s';
DO $$
BEGIN
  IF to_regclass('public.goat_revocations') IS NOT NULL THEN
    LOCK TABLE public.goat_revocations IN ACCESS EXCLUSIVE MODE;
  END IF;
END $$;

CREATE TABLE IF NOT EXISTS public.goat_revocations (
    id          uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    kind        text        NOT NULL CHECK (kind IN ('hydra.consent')),
    subject_id  text        NOT NULL,
    action      text        NOT NULL CHECK (action IN ('revoke', 'reinstate')),
    at          timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor       text        NOT NULL DEFAULT current_user,
    site        text        DEFAULT current_setting('cluster_name', true),
    cancels     uuid[]
);
CREATE INDEX IF NOT EXISTS goat_revocations_subject ON public.goat_revocations (kind, subject_id, at DESC, id DESC);

-- The kinds this site accepts. The check is replaced in place, so a ledger
-- installed by an earlier copy of this file accepts the kinds added since
-- (expand only: every kind listed before is listed still).
CREATE OR REPLACE FUNCTION goat_revocation_kinds() RETURNS text[]
LANGUAGE sql IMMUTABLE AS $$
  SELECT ARRAY['hydra.consent']  -- all of a subject's consents and their tokens ended
$$;
ALTER TABLE public.goat_revocations DROP CONSTRAINT IF EXISTS goat_revocations_kind_check;
-- NOT VALID: the ledger keeps every row, so a copy installed over a ledger
-- that holds a kind it does not list (a rollback) must not check old rows.
-- New rows are checked.
ALTER TABLE public.goat_revocations ADD CONSTRAINT goat_revocations_kind_check
  CHECK (kind = ANY (goat_revocation_kinds())) NOT VALID;

-- Staged kinds: recorded at this site only while live here. Local to the
-- site, never in a replication set. Same contract as netbird.sql.
CREATE OR REPLACE FUNCTION goat_revocation_staged_kinds() RETURNS text[]
LANGUAGE sql IMMUTABLE AS $$
  SELECT ARRAY['hydra.consent']
$$;
CREATE TABLE IF NOT EXISTS public.goat_revocation_kinds_live (
    kind  text        PRIMARY KEY,
    at    timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor text        NOT NULL DEFAULT current_user
);
-- A staged kind counts only while this site's goat_revocation_apply acts on
-- it. An apply without it installed over this file (a rollback without
-- hydra-consent-remove.sql) leaves the capture trigger and this function: the
-- kind then reads as not live and not accepted, so capture stops and each
-- peer stops recording the kind at its next reconcile.
CREATE OR REPLACE FUNCTION goat_revocation_kind_applies(p_kind text) RETURNS boolean
LANGUAGE sql STABLE AS $$
  SELECT coalesce((SELECT position(quote_literal(p_kind) IN p.prosrc) > 0 FROM pg_proc p
                    WHERE p.oid = to_regprocedure('public.goat_revocation_apply(text,text)')), false)
$$;
CREATE OR REPLACE FUNCTION goat_revocation_kind_live(p_kind text) RETURNS boolean
LANGUAGE sql STABLE AS $$
  SELECT NOT (p_kind = ANY (goat_revocation_staged_kinds()))
      OR (EXISTS (SELECT 1 FROM public.goat_revocation_kinds_live WHERE kind = p_kind)
          AND goat_revocation_kind_applies(p_kind))
$$;
CREATE OR REPLACE FUNCTION goat_revocation_kinds_reconcile(peers jsonb) RETURNS text[]
LANGUAGE plpgsql AS $$
DECLARE k text; peer text;
BEGIN
  IF jsonb_typeof(peers) IS DISTINCT FROM 'array' OR EXISTS (
       SELECT 1 FROM jsonb_array_elements(peers) e
        WHERE jsonb_typeof(e) IS DISTINCT FROM 'object'
           OR jsonb_typeof(e->'accepts') IS DISTINCT FROM 'array'
           OR jsonb_typeof(e->'live') IS DISTINCT FROM 'array') THEN
    RAISE EXCEPTION 'peers must be a JSON array of {"accepts": [...], "live": [...]}';
  END IF;
  SELECT l, coalesce(e->>'site', 'a peer') INTO k, peer FROM jsonb_array_elements(peers) e, jsonb_array_elements_text(e->'live') l
   WHERE NOT (l = ANY (goat_revocation_kinds())) LIMIT 1;
  IF k IS NOT NULL THEN
    RAISE EXCEPTION '% records revocation kind %, which this guard does not accept: install the newer guard here', peer, k;
  END IF;
  FOREACH k IN ARRAY goat_revocation_staged_kinds() LOOP
    IF goat_revocation_kind_applies(k)
       AND NOT EXISTS (SELECT 1 FROM jsonb_array_elements(peers) e WHERE NOT (e->'accepts' ? k)) THEN
      INSERT INTO public.goat_revocation_kinds_live (kind) VALUES (k) ON CONFLICT (kind) DO NOTHING;
    ELSE
      DELETE FROM public.goat_revocation_kinds_live WHERE kind = k;
    END IF;
  END LOOP;
  RETURN ARRAY(SELECT kind FROM public.goat_revocation_kinds_live ORDER BY kind);
END $$;
CREATE OR REPLACE FUNCTION goat_revocation_kinds_report() RETURNS jsonb
LANGUAGE sql STABLE AS $$
  SELECT jsonb_build_object('site', nullif(current_setting('cluster_name', true), ''),
                            'accepts', to_jsonb(ARRAY(SELECT k FROM unnest(goat_revocation_kinds()) k
                                                       WHERE NOT (k = ANY (goat_revocation_staged_kinds()))
                                                          OR goat_revocation_kind_applies(k))),
                            'live', coalesce((SELECT jsonb_agg(kind ORDER BY kind) FROM public.goat_revocation_kinds_live
                                               WHERE goat_revocation_kind_applies(kind)), '[]'::jsonb))
$$;

-- A reinstate row names the revoke events it cancels. Kept on the reinstate
-- row itself, not in a side table: one insert carries the whole decision, so
-- Spock can never apply a reinstatement without its cancel set or a cancel
-- set without its reinstatement. Added in place for a ledger installed before
-- the column existed (expand only; no existing row is rewritten).
ALTER TABLE public.goat_revocations ADD COLUMN IF NOT EXISTS cancels uuid[];
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint
                  WHERE conrelid = 'public.goat_revocations'::regclass
                    AND conname = 'goat_revocations_cancels_on_reinstate') THEN
    ALTER TABLE public.goat_revocations ADD CONSTRAINT goat_revocations_cancels_on_reinstate
      CHECK (action = 'reinstate' OR cancels IS NULL);
  END IF;
END $$;

CREATE OR REPLACE FUNCTION goat_revocations_immutable() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'goat_revocations is insert-only; use goat_reinstate()';
END $$;
DROP TRIGGER IF EXISTS goat_revocations_immutable ON public.goat_revocations;
CREATE TRIGGER goat_revocations_immutable BEFORE UPDATE OR DELETE ON public.goat_revocations
  FOR EACH ROW EXECUTE FUNCTION goat_revocations_immutable();
ALTER TABLE public.goat_revocations ENABLE ALWAYS TRIGGER goat_revocations_immutable;

-- A subject is revoked while any revoke event for it is not named in the
-- cancel set of a reinstate event for it. Set membership only: no event's
-- timestamp or arrival order enters the decision, so a site with a skewed
-- clock cannot order an older reinstatement after a newer revocation.
-- A reinstate row written before cancel sets existed (cancels IS NULL)
-- cancels nothing: such a subject reads as revoked until reinstated again.
CREATE OR REPLACE FUNCTION goat_revoked(p_kind text, p_subject text) RETURNS boolean
LANGUAGE sql STABLE AS $$
  SELECT EXISTS (
    SELECT 1 FROM public.goat_revocations r
     WHERE r.kind = p_kind AND r.subject_id = p_subject AND r.action = 'revoke'
       AND NOT EXISTS (
         SELECT 1 FROM public.goat_revocations c
          WHERE c.kind = p_kind AND c.subject_id = p_subject AND c.action = 'reinstate'
            AND r.id = ANY (c.cancels)))
$$;

-- The latest uncancelled revoke event's time, as Hydra stores its times:
-- UTC without zone. NULL when none stands.
CREATE OR REPLACE FUNCTION goat_revoked_at(p_kind text, p_subject text) RETURNS timestamp
LANGUAGE sql STABLE AS $$
  SELECT max(r.at) AT TIME ZONE 'UTC' FROM public.goat_revocations r
   WHERE r.kind = p_kind AND r.subject_id = p_subject AND r.action = 'revoke' AND isfinite(r.at)
     AND NOT EXISTS (
       SELECT 1 FROM public.goat_revocations c
        WHERE c.kind = p_kind AND c.subject_id = p_subject AND c.action = 'reinstate'
          AND r.id = ANY (c.cancels))
$$;

CREATE OR REPLACE FUNCTION goat_revoke(p_kind text, p_subject text, p_actor text DEFAULT current_user)
RETURNS void LANGUAGE sql AS $$
  INSERT INTO public.goat_revocations (kind, subject_id, action, actor) VALUES (p_kind, p_subject, 'revoke', p_actor)
$$;

-- Cancels every revoke event for the subject visible here now. A revoke made
-- elsewhere and not yet replicated is not named, so it stands when it lands.
CREATE OR REPLACE FUNCTION goat_reinstate(p_kind text, p_subject text, p_actor text DEFAULT current_user)
RETURNS void LANGUAGE sql AS $$
  INSERT INTO public.goat_revocations (kind, subject_id, action, actor, cancels)
  SELECT p_kind, p_subject, 'reinstate', p_actor, coalesce(array_agg(r.id ORDER BY r.id), '{}')
    FROM public.goat_revocations r
   WHERE r.kind = p_kind AND r.subject_id = p_subject AND r.action = 'revoke'
$$;

-- Historical baseline events get an id derived from (kind, subject) and no
-- site, so every site's baseline for a subject is the same event: a
-- reinstatement that cancels it at one site cancels the copy any other site
-- backfilled, including one that arrives later.
CREATE OR REPLACE FUNCTION goat_revocation_baseline_id(p_kind text, p_subject text) RETURNS uuid
LANGUAGE sql IMMUTABLE AS $$
  SELECT md5('goat-revocation-baseline:' || p_kind || ':' || p_subject)::uuid
$$;

-- The subject's consents held here, with every token issued under them. A
-- replicated apply runs with foreign-key cascades off, so each token table is
-- cleared by its own delete. On arrival every consent ends; on a re-apply only
-- those requested up to the latest revoke. Each table only where Hydra made it.
CREATE OR REPLACE FUNCTION goat_consent_end(p_subject text, p_upto timestamp) RETURNS integer
LANGUAGE plpgsql AS $$
DECLARE n integer := 0; m integer; t text; ids text[];
BEGIN
  IF to_regclass('public.hydra_oauth2_flow') IS NULL THEN RETURN 0; END IF;
  SELECT coalesce(array_agg(consent_challenge_id), '{}') INTO ids FROM public.hydra_oauth2_flow
   WHERE subject = p_subject AND consent_challenge_id IS NOT NULL
     AND (p_upto IS NULL OR requested_at <= p_upto);
  IF cardinality(ids) = 0 THEN RETURN 0; END IF;
  -- The flow first: a token Hydra inserts under it afterwards fails its
  -- foreign-key check instead of staying behind.
  DELETE FROM public.hydra_oauth2_flow WHERE consent_challenge_id = ANY (ids);
  GET DIAGNOSTICS m = ROW_COUNT; n := n + m;
  FOREACH t IN ARRAY ARRAY['hydra_oauth2_access', 'hydra_oauth2_refresh', 'hydra_oauth2_code',
                           'hydra_oauth2_oidc', 'hydra_oauth2_pkce'] LOOP
    CONTINUE WHEN to_regclass('public.' || t) IS NULL;
    EXECUTE format('DELETE FROM public.%I WHERE challenge_id = ANY ($1) OR request_id = ANY ($1)', t) USING ids;
    GET DIAGNOSTICS m = ROW_COUNT; n := n + m;
  END LOOP;
  RETURN n;
END $$;

CREATE OR REPLACE FUNCTION goat_revocation_apply(p_kind text, p_subject text) RETURNS integer
LANGUAGE plpgsql AS $$
DECLARE n integer := 0;
BEGIN
  IF NOT goat_revoked(p_kind, p_subject) THEN RETURN 0; END IF;
  CASE p_kind
    WHEN 'hydra.consent' THEN
      IF current_setting('goat.revocation_capturing', true) IS NOT DISTINCT FROM 'on' THEN
        RETURN 0;
      END IF;
      -- Part of this revocation, not a new one: capture skips it.
      PERFORM set_config('goat.revocation_applying', 'on', true);
      IF current_setting('goat.revocation_arrival', true) IS NOT DISTINCT FROM 'on' THEN
        n := goat_consent_end(p_subject, NULL);
      ELSE
        n := goat_consent_end(p_subject, goat_revoked_at(p_kind, p_subject));
      END IF;
      PERFORM set_config('goat.revocation_applying', 'off', true);
      RETURN n;
    ELSE
      -- A kind this copy accepts but does not act on.
      RETURN 0;
  END CASE;
END $$;

CREATE OR REPLACE FUNCTION goat_revocation_sweep() RETURNS integer
LANGUAGE plpgsql AS $$
DECLARE r record; n integer := 0;
BEGIN
  FOR r IN SELECT DISTINCT kind, subject_id FROM public.goat_revocations LOOP
    n := n + goat_revocation_apply(r.kind, r.subject_id);
  END LOOP;
  RETURN n;
END $$;

-- The delete re-runs at each site when the row lands there, at the site that
-- wrote it too, in Spock repair mode there (Hydra's consent and token tables
-- are in no replication set, so nothing else would replicate).
CREATE OR REPLACE FUNCTION goat_revocations_on_insert() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE local boolean := NOT pg_replication_origin_session_is_setup()
                         AND to_regprocedure('spock.repair_mode(boolean)') IS NOT NULL;
BEGIN
  IF local THEN PERFORM spock.repair_mode(true); END IF;
  PERFORM set_config('goat.revocation_arrival', 'on', true);
  PERFORM goat_revocation_apply(NEW.kind, NEW.subject_id);
  PERFORM set_config('goat.revocation_arrival', 'off', true);
  IF local THEN PERFORM spock.repair_mode(false); END IF;
  RETURN NULL;
END $$;
DROP TRIGGER IF EXISTS goat_revocations_on_insert ON public.goat_revocations;
CREATE TRIGGER goat_revocations_on_insert AFTER INSERT ON public.goat_revocations
  FOR EACH ROW EXECUTE FUNCTION goat_revocations_on_insert();
ALTER TABLE public.goat_revocations ENABLE ALWAYS TRIGGER goat_revocations_on_insert;

-- CAPTURE (origin-only, once the kind is live here). Installed where
-- hydra_oauth2_flow has the columns Hydra gives it.
DO $$
BEGIN
  IF (SELECT count(*) FROM pg_attribute WHERE attrelid = to_regclass('public.hydra_oauth2_flow')
         AND attname IN ('subject', 'state', 'consent_challenge_id', 'consent_error', 'requested_at') AND NOT attisdropped) <> 5 THEN
    RETURN;
  END IF;
  CREATE OR REPLACE FUNCTION goat_capture_consent() RETURNS trigger
  LANGUAGE plpgsql AS $f$
  DECLARE s text;
  BEGIN
    IF current_setting('goat.revocation_applying', true) IS NOT DISTINCT FROM 'on'
       OR current_query() !~* 'delete\s+from\s+"?hydra_oauth2_flow"?(\s+as\s+"?hydra_oauth2_flow"?)?\s+where\s.*consent_challenge_id\s+in\s*\('
       OR NOT goat_revocation_kind_live('hydra.consent') THEN
      RETURN NULL;
    END IF;
    -- Hydra has already ended here what the revoke named; the ledger row ends
    -- the subject's consents at the other sites only.
    PERFORM set_config('goat.revocation_capturing', 'on', true);
    FOR s IN SELECT DISTINCT g.subject FROM goat_flows_gone g
              WHERE g.consent_challenge_id IS NOT NULL AND g.state IN (5, 6)
                AND (g.consent_error IS NULL OR g.consent_error IN ('', '{}', 'null'))
              ORDER BY 1 LOOP
      PERFORM goat_revoke('hydra.consent', s, 'hydra');
    END LOOP;
    PERFORM set_config('goat.revocation_capturing', 'off', true);
    RETURN NULL;
  END $f$;
  DROP TRIGGER IF EXISTS goat_capture_consent ON public.hydra_oauth2_flow;
  CREATE TRIGGER goat_capture_consent AFTER DELETE ON public.hydra_oauth2_flow
    REFERENCING OLD TABLE AS goat_flows_gone
    FOR EACH STATEMENT EXECUTE FUNCTION goat_capture_consent();
END $$;

-- Membership uses synchronize_data=false. Import historical events without
-- changing their IDs, timestamps or payloads; reused IDs must match exactly.
-- This is an ordinary invoker-rights function, not a privilege grant.
CREATE OR REPLACE FUNCTION goat_revocations_merge(events jsonb) RETURNS integer
LANGUAGE plpgsql AS $$
DECLARE added integer;
BEGIN
  IF jsonb_typeof(events) IS DISTINCT FROM 'array' THEN
    RAISE EXCEPTION 'revocation history must be a JSON array';
  END IF;
  IF EXISTS (
    SELECT 1 FROM jsonb_array_elements(events) e
     WHERE jsonb_typeof(e) IS DISTINCT FROM 'object'
        OR NOT (e ?& ARRAY['id','kind','subject_id','action','at','actor','site','cancels'])
        OR (SELECT count(*) FROM jsonb_object_keys(e)) <> 8
  ) THEN
    RAISE EXCEPTION 'revocation history must contain complete event records';
  END IF;
  INSERT INTO public.goat_revocations (id,kind,subject_id,action,at,actor,site,cancels)
    SELECT id,kind,subject_id,action,at,actor,site,cancels
      FROM jsonb_populate_recordset(NULL::public.goat_revocations,events)
    ON CONFLICT (id) DO NOTHING;
  GET DIAGNOSTICS added = ROW_COUNT;
  -- Check after INSERT so a conflicting concurrent insertion is also seen.
  IF EXISTS (
    SELECT 1 FROM jsonb_populate_recordset(NULL::public.goat_revocations,events) e
    LEFT JOIN public.goat_revocations r ON r.id=e.id
    WHERE r.id IS NULL OR
      ROW(r.kind,r.subject_id,r.action,r.at,r.actor,r.site,r.cancels) IS DISTINCT FROM
      ROW(e.kind,e.subject_id,e.action,e.at,e.actor,e.site,e.cancels)
  ) THEN
    RAISE EXCEPTION 'revocation event ID collision; history was not overwritten';
  END IF;
  RETURN added;
END $$;


COMMIT;
