-- Revocation guard, Ory Kratos database (issue #1505, ADR 1193).
--
-- Same four parts as netbird.sql (capture, ledger, guard, re-apply), for the
-- replicated Kratos identities table:
--   - an identity set inactive, or deleted, is recorded in goat_revocations;
--   - no later write, local or replicated, can make it active again or bring
--     a deleted identity back;
--   - when the ledger row lands at a site, that site's copy is corrected AND
--     that site's sessions for the identity are deleted. Sessions are not
--     replicated (ADR 1010 D8), so this is what ends a revoked person's
--     sessions at every site, not only the one the revoke was sent to.
--
-- Reinstating: goat_reinstate('kratos.identity', '<uuid>', '<actor>') first,
-- then set the identity active through the admin API. The reinstate row names
-- the revoke events it cancels; a revoke from another site that had not yet
-- arrived is not cancelled (see goat_revoked).
--
-- A group removed from an identity's metadata_public.groups (inventory rule
-- X6, an extension of ADR 1193) is a revocation of kind
-- kratos.identity.group, subject '<identity uuid>/<group>'. Every later write
-- of the identity, replicated or local (a whole-row save such as the
-- owner's trait edit through Kratos, or a console page loaded before the
-- removal), is written without the group. Only goat_reinstate_identity_group
-- gives it back; a grant through the console or Kratos alone leaves the
-- group out.
--
-- Ending all of an identity's sessions (inventory rule X11: Kratos's admin
-- DELETE /admin/identities/{id}/sessions, the console's revoke-sessions) is
-- a revocation of kind kratos.sessions, subject '<identity uuid>'. Sessions
-- are not replicated, so the delete reaches one site only; when the ledger
-- row lands at another site, every session the identity holds there ends,
-- including one started while the sites were cut off; so does an import of
-- the event (goat_revocations_merge). A later re-apply
-- (goat_revocation_sweep) ends only sessions issued up to the latest revoke,
-- compared across two clocks (the revoking database's and this site's
-- Kratos): under skew it errs toward ending a session. Recorded for an
-- identity that still exists when a delete removes its sessions, unless the
-- statement selects rows by expires_at (Kratos's expiry cleanup) and removed
-- no unexpired one; the cascade of an identity delete records nothing. A
-- revoke at a site where the identity holds no session row deletes nothing
-- (Kratos answers 404) and is not recorded.
--
-- A rebuild hold (phoenix-import.md §2, ADR 1237 D3): before a site is
-- rebuilt, goatbuilder import --hold shuts off each person of its extract
-- with kind kratos.identity.rebuild_hold, subject the identity id, and the
-- import releases each one that passes its comb. While a hold stands the
-- identity is inactive at every site and its sessions end, as for
-- kratos.identity, but under a kind of its own: a release
-- (goat_rebuild_release_identity) cancels only rebuild holds, so an offboard
-- (kratos.identity) made during the hold stands after it, and an identity
-- is active again only once no kind holds it. The hold's state change is not
-- recorded as a kratos.identity revoke, and the backfill below leaves a held
-- identity out.
--
-- Rollout: kratos.identity.group, kratos.sessions and
-- kratos.identity.rebuild_hold are staged, as
-- netbird.sql describes: a site records one only while every peer's guard
-- accepts it (goat_revocation_kinds_reconcile, run by the installer from each
-- peer's goat_revocation_kinds_report()). Rolling back to a guard without
-- one: run its remove script first (kratos-identity-group-remove.sql,
-- kratos-sessions-remove.sql, kratos-rebuild-hold-remove.sql).
--
-- Idempotent. Runs after Kratos migrations have created its tables.

BEGIN;
SET LOCAL lock_timeout = '5s';
-- The ledger first: a Spock apply inserts a ledger row before it updates the
-- tables, so taking the ledger after them could deadlock with it.
DO $$
BEGIN
  IF to_regclass('public.goat_revocations') IS NOT NULL THEN
    LOCK TABLE public.goat_revocations IN ACCESS EXCLUSIVE MODE;
  END IF;
END $$;
LOCK TABLE public.identities IN SHARE ROW EXCLUSIVE MODE;

CREATE TABLE IF NOT EXISTS public.goat_revocations (
    id          uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    kind        text        NOT NULL CHECK (kind IN (
                    'kratos.identity',            -- identities.state set inactive
                    'kratos.identity.deleted')),  -- identities row deleted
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
  SELECT ARRAY['kratos.identity',          -- identities.state set inactive
               'kratos.identity.deleted',  -- identities row deleted
               'kratos.identity.group',    -- a group removed from metadata_public.groups
               'kratos.sessions',          -- all of an identity's sessions ended
               'kratos.identity.rebuild_hold'] -- held for a site rebuild's comb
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
  SELECT ARRAY['kratos.identity.group', 'kratos.sessions', 'kratos.identity.rebuild_hold']
$$;
CREATE TABLE IF NOT EXISTS public.goat_revocation_kinds_live (
    kind  text        PRIMARY KEY,
    at    timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor text        NOT NULL DEFAULT current_user
);
-- A staged kind counts only while this site's goat_revocation_apply acts on
-- it. An older copy of this file installed over this one (a rollback without
-- kratos-identity-group-remove.sql) replaces goat_revocation_apply and leaves
-- the group triggers and this function: the kind then reads as not live and
-- not accepted, so capture stops, a local group removal still saves, and each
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

-- A revoked identity's state_changed_at is taken from the ledger, not from a
-- site's clock: the guard and the apply path set it on every write, so an
-- identity deactivated at two sites, each stamping its own clock, ends with
-- the same row at both. The latest uncancelled revoke event; Kratos stores
-- the column as UTC without zone. NULL when only a backfilled event (at
-- -infinity) stands: that row keeps its own stamp.
CREATE OR REPLACE FUNCTION goat_revoked_at(p_kind text, p_subject text) RETURNS timestamp
LANGUAGE sql STABLE AS $$
  SELECT max(r.at) AT TIME ZONE 'UTC' FROM public.goat_revocations r
   WHERE r.kind = p_kind AND r.subject_id = p_subject AND r.action = 'revoke' AND isfinite(r.at)
     AND NOT EXISTS (
       SELECT 1 FROM public.goat_revocations c
        WHERE c.kind = p_kind AND c.subject_id = p_subject AND c.action = 'reinstate'
          AND r.id = ANY (c.cancels))
$$;

-- The two kinds that keep an identity inactive: an offboard or deactivation
-- (kratos.identity) and a rebuild hold. Either standing holds it; its stamp is
-- the latest of their uncancelled revokes, the same at every site.
CREATE OR REPLACE FUNCTION goat_identity_held(p_subject text) RETURNS boolean
LANGUAGE sql STABLE AS $$
  SELECT goat_revoked('kratos.identity', p_subject) OR goat_revoked('kratos.identity.rebuild_hold', p_subject)
$$;
CREATE OR REPLACE FUNCTION goat_identity_held_at(p_subject text) RETURNS timestamp
LANGUAGE sql STABLE AS $$
  SELECT greatest(goat_revoked_at('kratos.identity', p_subject), goat_revoked_at('kratos.identity.rebuild_hold', p_subject))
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

-- Sessions live in this site's database only. The table exists wherever
-- Kratos runs; guard for a database without it (tests, partial installs).
-- A kratos.identity.group subject is '<identity uuid>/<group>'; the group
-- is everything after the first '/'.
CREATE OR REPLACE FUNCTION goat_group_subject(p_identity uuid, p_group text) RETURNS text
LANGUAGE sql IMMUTABLE AS $$ SELECT p_identity::text || '/' || p_group $$;
CREATE OR REPLACE FUNCTION goat_group_subject_identity(p_subject text) RETURNS uuid
LANGUAGE sql IMMUTABLE AS $$ SELECT split_part(p_subject, '/', 1)::uuid $$;
CREATE OR REPLACE FUNCTION goat_group_subject_group(p_subject text) RETURNS text
LANGUAGE sql IMMUTABLE AS $$ SELECT substr(p_subject, position('/' IN p_subject) + 1) $$;

CREATE OR REPLACE FUNCTION goat_revocation_apply(p_kind text, p_subject text) RETURNS integer
LANGUAGE plpgsql AS $$
DECLARE n integer := 0; m integer;
BEGIN
  IF NOT goat_revoked(p_kind, p_subject) THEN RETURN 0; END IF;
  CASE p_kind
    WHEN 'kratos.identity', 'kratos.identity.rebuild_hold' THEN
      UPDATE public.identities
         SET state = 'inactive', state_changed_at = coalesce(goat_identity_held_at(p_subject), state_changed_at)
       WHERE id = p_subject::uuid
         AND (state <> 'inactive'
              OR state_changed_at IS DISTINCT FROM coalesce(goat_identity_held_at(p_subject), state_changed_at));
      GET DIAGNOSTICS n = ROW_COUNT;
    WHEN 'kratos.identity.deleted' THEN
      -- The child rows too: Spock applies with foreign-key triggers off, so a
      -- cascade does not run at a site that receives the delete, and rows the
      -- owner re-issued while cut off would outlive the identity (ADR 1205).
      -- (Each only where Kratos created the table; test schemas carry fewer.)
      IF to_regclass('public.identity_credential_identifiers') IS NOT NULL THEN
        DELETE FROM public.identity_credential_identifiers
         WHERE identity_credential_id IN (SELECT id FROM public.identity_credentials WHERE identity_id = p_subject::uuid);
      END IF;
      IF to_regclass('public.identity_credentials') IS NOT NULL THEN
        DELETE FROM public.identity_credentials WHERE identity_id = p_subject::uuid;
      END IF;
      IF to_regclass('public.identity_verifiable_addresses') IS NOT NULL THEN
        DELETE FROM public.identity_verifiable_addresses WHERE identity_id = p_subject::uuid;
      END IF;
      IF to_regclass('public.identity_recovery_addresses') IS NOT NULL THEN
        DELETE FROM public.identity_recovery_addresses WHERE identity_id = p_subject::uuid;
      END IF;
      DELETE FROM public.identities WHERE id = p_subject::uuid;
      GET DIAGNOSTICS n = ROW_COUNT;
    WHEN 'kratos.identity.group' THEN
      -- Not a new decision: capture skips the correction.
      PERFORM set_config('goat.revocation_applying', 'on', true);
      IF EXISTS (SELECT 1 FROM pg_attribute WHERE attrelid = 'public.identities'::regclass
                    AND attname = 'metadata_public' AND NOT attisdropped) THEN
        EXECUTE 'UPDATE public.identities
                    SET metadata_public = jsonb_set(metadata_public, ''{groups}'', (metadata_public->''groups'') - $2)
                  WHERE id = $1 AND jsonb_typeof(metadata_public->''groups'') = ''array''
                    AND metadata_public->''groups'' ? $2'
          USING goat_group_subject_identity(p_subject), goat_group_subject_group(p_subject);
      END IF;
      GET DIAGNOSTICS n = ROW_COUNT;
      PERFORM set_config('goat.revocation_applying', 'off', true);
      -- A group's removal does not end the person's sessions.
      RETURN n;
    WHEN 'kratos.sessions' THEN
      -- On arrival (goat_revocations_on_insert) every session held here
      -- ends; on a later re-apply only those issued up to the latest revoke.
      -- Kratos stores issued_at as UTC without zone.
      IF EXISTS (SELECT 1 FROM pg_attribute WHERE attrelid = to_regclass('public.sessions')
                    AND attname = 'issued_at' AND NOT attisdropped) THEN
        PERFORM set_config('goat.revocation_applying', 'on', true);
        IF current_setting('goat.revocation_arrival', true) IS NOT DISTINCT FROM 'on' THEN
          DELETE FROM public.sessions WHERE identity_id = p_subject::uuid;
        ELSE
          EXECUTE 'DELETE FROM public.sessions WHERE identity_id = $1 AND issued_at <= $2'
            USING p_subject::uuid, goat_revoked_at(p_kind, p_subject);
        END IF;
        GET DIAGNOSTICS n = ROW_COUNT;
        PERFORM set_config('goat.revocation_applying', 'off', true);
      END IF;
      RETURN n;
    ELSE
      -- A kind this copy accepts but does not act on.
      RETURN 0;
  END CASE;
  IF to_regclass('public.sessions') IS NOT NULL THEN
    -- Part of this revocation, not a new one: session capture skips it.
    PERFORM set_config('goat.revocation_applying', 'on', true);
    DELETE FROM public.sessions WHERE identity_id = p_subject::uuid;
    GET DIAGNOSTICS m = ROW_COUNT; n := n + m;
    PERFORM set_config('goat.revocation_applying', 'off', true);
  END IF;
  RETURN n;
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

-- At the site that writes the ledger row, the correction is made in Spock
-- repair mode, so only the ledger row replicates. Each site corrects its own
-- copy when the row lands. A replicated correction would carry this site's
-- whole identity row, which then overwrites an edit the owner made while cut
-- off: the apply that lands the ledger row also marks the identity row as the
-- revoking site's, so the next change from that site is taken without a
-- conflict check (ADR 1205 D6).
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

-- CAPTURE (origin-only).
CREATE OR REPLACE FUNCTION goat_capture_identities() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN
    IF NOT goat_revoked('kratos.identity.deleted', OLD.id::text) THEN
      PERFORM goat_revoke('kratos.identity.deleted', OLD.id::text, 'kratos');
    END IF;
  ELSIF NEW.state = 'inactive' AND OLD.state <> 'inactive'
        AND NOT goat_identity_held(NEW.id::text) THEN
    PERFORM goat_revoke('kratos.identity', NEW.id::text, 'kratos');
  END IF;
  RETURN NULL;
END $$;
DROP TRIGGER IF EXISTS goat_capture ON public.identities;
CREATE TRIGGER goat_capture AFTER UPDATE OF state OR DELETE ON public.identities
  FOR EACH ROW EXECUTE FUNCTION goat_capture_identities();

-- GUARD (ALWAYS).
CREATE OR REPLACE FUNCTION goat_guard_identities() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF goat_revoked('kratos.identity.deleted', NEW.id::text) THEN RETURN NULL; END IF;
  IF goat_identity_held(NEW.id::text) THEN
    NEW.state := 'inactive';
    NEW.state_changed_at := coalesce(goat_identity_held_at(NEW.id::text), NEW.state_changed_at);
  END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS goat_guard ON public.identities;
CREATE TRIGGER goat_guard BEFORE INSERT OR UPDATE ON public.identities
  FOR EACH ROW EXECUTE FUNCTION goat_guard_identities();
ALTER TABLE public.identities ENABLE ALWAYS TRIGGER goat_guard;

-- A deleted identity's child rows that arrive later (the owner re-issued its
-- credentials while cut off) are dropped on arrival.
CREATE OR REPLACE FUNCTION goat_guard_identity_children() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE owner uuid;
BEGIN
  IF TG_TABLE_NAME = 'identity_credential_identifiers' THEN
    -- Kratos inserts the credential before its identifiers, so a missing
    -- credential here is one this guard already dropped.
    SELECT identity_id INTO owner FROM public.identity_credentials WHERE id = NEW.identity_credential_id;
    IF owner IS NULL THEN RETURN NULL; END IF;
  ELSE
    owner := NEW.identity_id;
  END IF;
  IF goat_revoked('kratos.identity.deleted', owner::text) THEN RETURN NULL; END IF;
  RETURN NEW;
END $$;
DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['identity_credentials', 'identity_credential_identifiers',
                           'identity_verifiable_addresses', 'identity_recovery_addresses'] LOOP
    CONTINUE WHEN to_regclass('public.' || t) IS NULL;
    EXECUTE format('DROP TRIGGER IF EXISTS goat_guard ON public.%I', t);
    EXECUTE format('CREATE TRIGGER goat_guard BEFORE INSERT OR UPDATE ON public.%I
                      FOR EACH ROW EXECUTE FUNCTION goat_guard_identity_children()', t);
    EXECUTE format('ALTER TABLE public.%I ENABLE ALWAYS TRIGGER goat_guard', t);
  END LOOP;
END $$;

-- Group removals (kratos.identity.group). No trigger re-grants: only
-- goat_reinstate_identity_group does.
--   goat_guard_groups    BEFORE, ALWAYS: an identity's row is written without
--                        any group removed from it and not reinstated.
--   goat_capture_groups  AFTER, origin-only: each group a local write removes
--                        from metadata_public.groups appends a revoke, once
--                        the kind is live here. Not for the re-apply's
--                        correction.
-- Installed where identities has metadata_public, as every Kratos has.
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_attribute WHERE attrelid = 'public.identities'::regclass
                   AND attname = 'metadata_public' AND NOT attisdropped) THEN
    RETURN;
  END IF;
  CREATE OR REPLACE FUNCTION goat_guard_identities_groups() RETURNS trigger
  LANGUAGE plpgsql AS $f$
  DECLARE kept jsonb;
  BEGIN
    IF jsonb_typeof(NEW.metadata_public->'groups') IS DISTINCT FROM 'array' THEN RETURN NEW; END IF;
    SELECT coalesce(jsonb_agg(g ORDER BY o), '[]'::jsonb) INTO kept
      FROM jsonb_array_elements(NEW.metadata_public->'groups') WITH ORDINALITY AS a(g, o)
     WHERE jsonb_typeof(g) IS DISTINCT FROM 'string'
        OR NOT goat_revoked('kratos.identity.group', goat_group_subject(NEW.id, g #>> '{}'));
    IF kept IS DISTINCT FROM NEW.metadata_public->'groups' THEN
      NEW.metadata_public := jsonb_set(NEW.metadata_public, '{groups}', kept);
    END IF;
    RETURN NEW;
  END $f$;
  DROP TRIGGER IF EXISTS goat_guard_groups ON public.identities;
  CREATE TRIGGER goat_guard_groups BEFORE INSERT OR UPDATE ON public.identities
    FOR EACH ROW EXECUTE FUNCTION goat_guard_identities_groups();
  ALTER TABLE public.identities ENABLE ALWAYS TRIGGER goat_guard_groups;

  CREATE OR REPLACE FUNCTION goat_capture_identities_groups() RETURNS trigger
  LANGUAGE plpgsql AS $f$
  DECLARE g text; subject text;
  BEGIN
    IF current_setting('goat.revocation_applying', true) IS NOT DISTINCT FROM 'on'
       OR NOT goat_revocation_kind_live('kratos.identity.group')
       OR jsonb_typeof(OLD.metadata_public->'groups') IS DISTINCT FROM 'array' THEN
      RETURN NULL;
    END IF;
    FOR g IN SELECT x #>> '{}' FROM jsonb_array_elements(OLD.metadata_public->'groups') x
              WHERE jsonb_typeof(x) = 'string'
                AND NOT (coalesce(NEW.metadata_public->'groups', '[]'::jsonb) @> jsonb_build_array(x)) LOOP
      subject := goat_group_subject(NEW.id, g);
      IF NOT goat_revoked('kratos.identity.group', subject) THEN
        PERFORM goat_revoke('kratos.identity.group', subject, 'kratos');
      END IF;
    END LOOP;
    RETURN NULL;
  END $f$;
  DROP TRIGGER IF EXISTS goat_capture_groups ON public.identities;
  CREATE TRIGGER goat_capture_groups AFTER UPDATE OF metadata_public ON public.identities
    FOR EACH ROW EXECUTE FUNCTION goat_capture_identities_groups();
END $$;

-- Session ends (kratos.sessions). Origin-only, once the kind is live here:
-- a DELETE of an identity's sessions, while the identity still exists,
-- records one revoke for it. Kratos deletes sessions in two statements: the
-- admin revoke-all (WHERE identity_id = ..., expired rows included) and its
-- expiry cleanup (rows selected by expires_at, all expired). A statement
-- whose text selects by expires_at records only an identity it removed an
-- unexpired session of, so the cleanup records nothing; any other delete
-- records. The test reads the client's whole statement text
-- (current_query()), the form Kratos sends: a delete of only expired rows
-- run inside a function, or in a script whose text does not name
-- expires_at, is recorded, and a revoke-all over only expired rows whose text names
-- expires_at elsewhere (a comment) is not. A single session is ended by
-- setting active = false. A delete made
-- by the re-apply records nothing. Installed where sessions has the columns
-- Kratos gives it.
DO $$
BEGIN
  IF (SELECT count(*) FROM pg_attribute WHERE attrelid = to_regclass('public.sessions')
         AND attname IN ('identity_id', 'expires_at', 'issued_at') AND NOT attisdropped) <> 3 THEN
    RETURN;
  END IF;
  CREATE OR REPLACE FUNCTION goat_capture_sessions() RETURNS trigger
  LANGUAGE plpgsql AS $f$
  DECLARE i uuid;
  BEGIN
    IF current_setting('goat.revocation_applying', true) IS NOT DISTINCT FROM 'on'
       OR NOT goat_revocation_kind_live('kratos.sessions') THEN
      RETURN NULL;
    END IF;
    FOR i IN SELECT DISTINCT g.identity_id FROM goat_sessions_gone g
              WHERE (g.expires_at > clock_timestamp() AT TIME ZONE 'UTC'
                     OR current_query() !~* 'expires_at')
                AND EXISTS (SELECT 1 FROM public.identities d WHERE d.id = g.identity_id)
              ORDER BY 1 LOOP
      PERFORM goat_revoke('kratos.sessions', i::text, 'kratos');
    END LOOP;
    RETURN NULL;
  END $f$;
  DROP TRIGGER IF EXISTS goat_capture_sessions ON public.sessions;
  CREATE TRIGGER goat_capture_sessions AFTER DELETE ON public.sessions
    REFERENCING OLD TABLE AS goat_sessions_gone
    FOR EACH STATEMENT EXECUTE FUNCTION goat_capture_sessions();
END $$;

-- Baseline inactive identities that existed before capture was installed.
-- The id is goat_revocation_baseline_id(kind, subject), so every site's
-- baseline for an identity is one event, cancelled by a reinstatement at any
-- site even when another site's copy arrives later. `at` is informational.
INSERT INTO public.goat_revocations (id, kind, subject_id, action, at, actor, site)
SELECT goat_revocation_baseline_id('kratos.identity', i.id::text), 'kratos.identity', i.id::text, 'revoke',
       '-infinity'::timestamptz, 'guard-backfill', NULL
  FROM public.identities i
 WHERE i.state = 'inactive' AND NOT EXISTS (
   SELECT 1 FROM public.goat_revocations r
    WHERE r.kind IN ('kratos.identity', 'kratos.identity.rebuild_hold') AND r.subject_id = i.id::text);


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


-- Re-issue an identity's rows with the same ids, so a site that discarded
-- them (a same-email collision at heal, ADR 1205 D7) receives them as fresh
-- inserts once its own colliding identity is gone. Run at the owner site by
-- spock-hub-directives for an identity_resave directive. Replica role keeps
-- the capture trigger from reading the delete as a revocation; logical
-- decoding still carries every row. Refused at any site but the identity's
-- owner (goat_owner_assert, hub-authority/kratos.sql, ADR 1205 D6) once that
-- file is installed.
CREATE OR REPLACE FUNCTION goat_identity_resave(p_identity uuid) RETURNS integer
LANGUAGE plpgsql AS $$
BEGIN
  IF to_regprocedure('public.goat_owner_assert(uuid,text)') IS NOT NULL THEN
    PERFORM public.goat_owner_assert(p_identity, 'a resave');
  END IF;
  RETURN public.goat_identity_reissue(p_identity);
END $$;

-- The re-issue itself, without the owner check: goat_identity_resave above,
-- and the owner's re-assert after heal (goat_owner_reassert,
-- hub-authority/kratos.sql), which checks this site may re-issue first.
CREATE OR REPLACE FUNCTION goat_identity_reissue(p_identity uuid) RETURNS integer
LANGUAGE plpgsql AS $$
DECLARE n integer;
BEGIN
  SET LOCAL session_replication_role = replica;
  CREATE TEMP TABLE r_i  ON COMMIT DROP AS SELECT * FROM public.identities WHERE id = p_identity;
  GET DIAGNOSTICS n = ROW_COUNT;
  IF n = 0 THEN RAISE EXCEPTION 'identity % is not here', p_identity; END IF;
  CREATE TEMP TABLE r_c  ON COMMIT DROP AS SELECT * FROM public.identity_credentials WHERE identity_id = p_identity;
  CREATE TEMP TABLE r_ci ON COMMIT DROP AS SELECT * FROM public.identity_credential_identifiers
                                            WHERE identity_credential_id IN (SELECT id FROM r_c);
  CREATE TEMP TABLE r_va ON COMMIT DROP AS SELECT * FROM public.identity_verifiable_addresses WHERE identity_id = p_identity;
  CREATE TEMP TABLE r_ra ON COMMIT DROP AS SELECT * FROM public.identity_recovery_addresses WHERE identity_id = p_identity;
  DELETE FROM public.identity_credential_identifiers WHERE id IN (SELECT id FROM r_ci);
  DELETE FROM public.identity_credentials           WHERE id IN (SELECT id FROM r_c);
  DELETE FROM public.identity_verifiable_addresses  WHERE id IN (SELECT id FROM r_va);
  DELETE FROM public.identity_recovery_addresses    WHERE id IN (SELECT id FROM r_ra);
  DELETE FROM public.identities                     WHERE id = p_identity;
  INSERT INTO public.identities                     SELECT * FROM r_i;
  INSERT INTO public.identity_credentials           SELECT * FROM r_c;
  INSERT INTO public.identity_credential_identifiers SELECT * FROM r_ci;
  INSERT INTO public.identity_verifiable_addresses  SELECT * FROM r_va;
  INSERT INTO public.identity_recovery_addresses    SELECT * FROM r_ra;
  SELECT count(*) INTO n FROM (SELECT 1 FROM r_c UNION ALL SELECT 1 FROM r_ci UNION ALL SELECT 1 FROM r_va UNION ALL SELECT 1 FROM r_ra) x;
  RETURN n + 1;
END $$;
REVOKE ALL ON FUNCTION goat_identity_reissue(uuid) FROM PUBLIC;

-- Privileged management-host recovery only; the console receives no SQL
-- credentials. Deleted identities require a separate recovery decision.
CREATE OR REPLACE FUNCTION goat_reinstate_identity(p_identity uuid, p_actor text)
RETURNS boolean LANGUAGE plpgsql AS $$
BEGIN
  IF btrim(p_actor) = '' OR length(p_actor) > 800 THEN
    RAISE EXCEPTION 'an attributed reinstatement reason is required';
  END IF;
  PERFORM 1 FROM public.identities WHERE id=p_identity FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'identity does not exist'; END IF;
  IF goat_revoked('kratos.identity.deleted',p_identity::text) THEN
    RAISE EXCEPTION 'deleted identity cannot be reinstated by activation';
  END IF;
  PERFORM goat_reinstate('kratos.identity',p_identity::text,p_actor);
  RETURN NOT goat_revoked('kratos.identity',p_identity::text);
END $$;

-- The explicit re-grant of a removed group: cancels every removal of the
-- group from the identity that this site holds, after which a grant through
-- the console or Kratos keeps it. Privileged management-host use, as
-- goat_reinstate_identity.
CREATE OR REPLACE FUNCTION goat_reinstate_identity_group(p_identity uuid, p_group text, p_actor text)
RETURNS boolean LANGUAGE plpgsql AS $$
BEGIN
  IF btrim(p_actor) = '' OR length(p_actor) > 800 THEN
    RAISE EXCEPTION 'an attributed reinstatement reason is required';
  END IF;
  IF p_group IS NULL OR btrim(p_group) = '' THEN
    RAISE EXCEPTION 'a group is required';
  END IF;
  PERFORM 1 FROM public.identities WHERE id = p_identity FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'identity does not exist'; END IF;
  PERFORM goat_reinstate('kratos.identity.group', goat_group_subject(p_identity, p_group), p_actor);
  RETURN NOT goat_revoked('kratos.identity.group', goat_group_subject(p_identity, p_group));
END $$;

-- A site rebuild's hold and release (phoenix-import.md §2), run by
-- goatbuilder import at the hub. The hold records a new revoke on every call,
-- so a release at a site that saw only an earlier hold does not end a later
-- one. The release cancels every rebuild hold of the identity this site
-- holds now, and no other kind; it returns whether the identity is free,
-- that is, no kind holds it. It does not make the identity active: the import
-- does that through the Kratos admin API, as after goat_reinstate_identity.
-- Privileged management-host use, as goat_reinstate_identity.
CREATE OR REPLACE FUNCTION goat_rebuild_hold_identity(p_identity uuid, p_actor text)
RETURNS boolean LANGUAGE plpgsql AS $$
BEGIN
  IF p_actor IS NULL OR p_actor !~ '^phoenix-import-hold:[0-9a-f]{64}$' THEN
    RAISE EXCEPTION 'a rebuild hold names the extract it holds for: phoenix-import-hold:<extract SHA-256>, got %', quote_literal(coalesce(p_actor, ''));
  END IF;
  IF NOT goat_revocation_kind_live('kratos.identity.rebuild_hold') THEN
    RAISE EXCEPTION 'revocation kind kratos.identity.rebuild_hold is not live at this site: every peer''s guard must accept it (ory-narrow-repset reconciles it)';
  END IF;
  PERFORM 1 FROM public.identities WHERE id = p_identity FOR UPDATE;
  IF NOT FOUND THEN RETURN false; END IF;
  PERFORM goat_revoke('kratos.identity.rebuild_hold', p_identity::text, p_actor);
  RETURN goat_revoked('kratos.identity.rebuild_hold', p_identity::text);
END $$;
REVOKE ALL ON FUNCTION goat_rebuild_hold_identity(uuid, text) FROM PUBLIC;

CREATE OR REPLACE FUNCTION goat_rebuild_release_identity(p_identity uuid, p_actor text)
RETURNS boolean LANGUAGE plpgsql AS $$
BEGIN
  IF p_actor IS NULL OR p_actor !~ '^phoenix-import:[0-9a-f]{64}$' THEN
    RAISE EXCEPTION 'a rebuild release names its validation record: phoenix-import:<validation record SHA-256>, got %', quote_literal(coalesce(p_actor, ''));
  END IF;
  PERFORM 1 FROM public.identities WHERE id = p_identity FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'identity does not exist'; END IF;
  IF goat_revoked('kratos.identity.rebuild_hold', p_identity::text) THEN
    PERFORM goat_reinstate('kratos.identity.rebuild_hold', p_identity::text, p_actor);
  END IF;
  RETURN NOT goat_identity_held(p_identity::text)
     AND NOT goat_revoked('kratos.identity.deleted', p_identity::text);
END $$;
REVOKE ALL ON FUNCTION goat_rebuild_release_identity(uuid, text) FROM PUBLIC;

-- The revoke an offboard makes, without a Kratos admin write (inventory C11).
-- PATCH /admin/identities/{id} with state=inactive makes Kratos rewrite the
-- identity's credential rows; made at two cut-off sites, the two rewrites
-- collide on heal and Spock discards the whole transaction, the ledger row
-- with it. goat_revoke_identity records the revocation in the ledger instead:
-- the ledger's insert trigger sets the identity inactive here and ends its
-- sessions, and the ledger row does the same at every other site. It only
-- revokes; it cannot reinstate, read a row or change anything else.
--
-- It runs as goat_identity_revoke_owner, a role nobody logs in as, holding
-- only the privileges the ledger's triggers need. goat_identity_revoker may
-- call it and nothing else; it is NOLOGIN here, and the deployment gives it a
-- login and a password (ory-narrow-repset) for the onboard-runner.
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'goat_identity_revoke_owner') THEN
    CREATE ROLE goat_identity_revoke_owner NOLOGIN;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'goat_identity_revoker') THEN
    CREATE ROLE goat_identity_revoker NOLOGIN;
  END IF;
END $$;
ALTER ROLE goat_identity_revoke_owner NOLOGIN;
GRANT USAGE ON SCHEMA public TO goat_identity_revoke_owner;
GRANT SELECT, INSERT ON public.goat_revocations TO goat_identity_revoke_owner;
GRANT SELECT, UPDATE ON public.identities TO goat_identity_revoke_owner;
DO $$
BEGIN
  IF to_regclass('public.sessions') IS NOT NULL THEN
    GRANT SELECT, DELETE ON public.sessions TO goat_identity_revoke_owner;
  END IF;
  IF to_regclass('public.goat_revocation_kinds_live') IS NOT NULL THEN
    GRANT SELECT ON public.goat_revocation_kinds_live TO goat_identity_revoke_owner;
  END IF;
  -- The ledger's insert trigger puts the local apply in repair mode.
  IF to_regnamespace('spock') IS NOT NULL THEN
    GRANT USAGE ON SCHEMA spock TO goat_identity_revoke_owner;
  END IF;
END $$;
GRANT EXECUTE ON FUNCTION pg_catalog.pg_replication_origin_session_is_setup() TO goat_identity_revoke_owner;

CREATE OR REPLACE FUNCTION goat_revoke_identity(p_identity uuid, p_actor text)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  IF p_actor IS NULL OR btrim(p_actor) = '' OR length(p_actor) > 256 OR p_actor ~ '[\r\n]' THEN
    RAISE EXCEPTION 'an attributed, single-line actor is required';
  END IF;
  PERFORM 1 FROM public.identities WHERE id = p_identity FOR UPDATE;
  IF NOT FOUND THEN RETURN false; END IF;
  IF NOT goat_revoked('kratos.identity', p_identity::text) THEN
    PERFORM goat_revoke('kratos.identity', p_identity::text, p_actor);
  END IF;
  RETURN goat_revoked('kratos.identity', p_identity::text);
END $$;
ALTER FUNCTION goat_revoke_identity(uuid, text) OWNER TO goat_identity_revoke_owner;
REVOKE ALL ON FUNCTION goat_revoke_identity(uuid, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION goat_revoke_identity(uuid, text) TO goat_identity_revoker;
GRANT USAGE ON SCHEMA public TO goat_identity_revoker;

COMMIT;
