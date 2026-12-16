-- Revocation guard, NetBird management database (issue #1505, ADR 1193).
--
-- Spock settles a conflict per row by last writer wins. A revocation made at
-- one site during a partition is undone on rejoin by any later write to the
-- same row at the other site: a setup-key use, a user login, a peer connect.
-- This file makes revocations absorbing on the replicated NetBird tables:
--
--   1. CAPTURE  - local writes that revoke (key revoked, user blocked, peer or
--                 key deleted) append a row to goat_revocations. Origin-only
--                 triggers: they fire for NetBird's own writes, not for Spock
--                 apply, so no revoke path has to change.
--   2. LEDGER   - goat_revocations is insert-only and replicated. Inserts with
--                 fresh uuid keys never conflict, so after a rejoin every site
--                 holds every revocation.
--   3. GUARD    - ALWAYS triggers (they fire for Spock apply too) stop any
--                 write, local or replicated, from undoing a recorded
--                 revocation, and drop writes that would bring a deleted peer
--                 or key back.
--   4. RE-APPLY - when a ledger row lands at a site, the revocation is applied
--                 to that site's copy, so a stale row that won the merge is
--                 corrected.
--
-- Undoing a revocation is a deliberate act: goat_reinstate(kind, subject,
-- actor) appends a reinstate row naming the revoke events it cancels, after
-- which the normal unblock works. A revoke made at another site that the
-- reinstating site had not yet received is not cancelled by it.
-- An unblock through the NetBird API alone leaves the user blocked.
--
-- A role demotion (inventory rule X6, an extension of ADR 1193): a local
-- change of a user's role to one that holds fewer of NetBird's permissions
-- is a revocation that caps the user at the new role, of kind
-- netbird.user.role (capped at user) or netbird.user.role.<role> (auditor,
-- network_admin, admin). Every later write that carries a role above a
-- standing cap, a replicated row or a local whole-row save of the role it
-- read (a login, a stale dashboard page), is written with the greatest role
-- under every cap. The owner role is ordered like any other: an owner who
-- hands ownership on is capped at the role they keep, so a stale save at
-- another site cannot make them owner again. A role NetBird does not define
-- is ordered under owner only, so a cap holds it down. Undoing a cap is
-- deliberate, as for a block: goat_reinstate_netbird_role(user, actor)
-- cancels every cap this site holds for the user, after which a grant
-- works. A site whose users table has no role column installs without the
-- triggers, and applies no cap.
--
-- A revocation of a subject (inventory rule X5): an offboard or a portal
-- machine cut acts through the NetBird API on the peers and keys its own
-- site lists, so a key minted or a peer enrolled for the same person or
-- machine at another site while the sites were cut off has ids no row-keyed
-- kind names. goat_revoke_netbird_subject(subject, actor) records kind
-- netbird.subject. A subject is one of three forms, checked on every ledger
-- row however it arrives: an operator stem peer-<handle>[-<org tag>]-<goatnet>
-- (the anchor the revoke selector uses, ops/identity/peer-name-grammar.yaml)
-- or a machine key stem machine-<handle> (the portal's key name), each
-- matching a name that is the stem or starts with the stem and '-'; or
-- =<name>, matching that exact name (a machine renamed to its bare handle).
-- The recording step records every form a principal's names take (both the
-- tagged and the untagged stem when the tag is the handle). Recording, and
-- the row landing at any site, waits for peers and keys being written there
-- to commit, then deletes the subject's peers and revokes its keys there.
-- While it stands, a local new key or peer of the subject, or a rename into
-- it, is refused; a replicated key of the subject is stored revoked and a
-- replicated peer of it dropped, so every site ends with no usable key and
-- no peer of the subject. goat_reinstate('netbird.subject', subject, actor)
-- is the re-grant. The guard stands down at a site whose apply no longer
-- acts on the kind (an older copy installed over this one), since that site
-- can no longer take a reinstatement of it. A site whose peers and
-- setup_keys have no name column installs without the subject guard and
-- records no subject.
--
-- A hold (inventory rule X6): the quarantine lane moves a peer out of its
-- groups into a probation group, a privilege removal another writer (the
-- warrant timer, a group save built from a stale list) would undo.
-- goat_netbird_hold(peer, groups, probation group, actor) records kind
-- netbird.hold once per group the peer is held out of, subject
-- <peer id>/<group id>, and once for the probation group it is kept in,
-- subject <peer id>/+<group id>, so the hold's record is in the replicated
-- ledger at every site. Every call records new events, so a release at
-- another site that saw only an earlier hold does not end this one.
-- Recording, and the rows landing at any site, wait for group saves in
-- flight there to commit, then take the peer out of each held group and put
-- it in the probation group there. While it stands, every write putting the
-- peer back in a held group, local or replicated, is dropped (a refusal
-- would fail the whole group save, and every other member's change with
-- it), and a delete or move of the peer's probation row, local or
-- replicated, is undone when its transaction commits if the peer and the
-- group still exist. goat_netbird_hold_release(peer,
-- actor) is the release: it reinstates the holds this site holds for the
-- peer and returns the groups it was held out of, which the lane then puts
-- the peer back into; a hold made at another site and not yet seen here
-- still stands. The guards stand down at a site whose apply no longer acts
-- on the kind. A site with no group_peers table records no hold.
--
-- A rebuild hold (phoenix-import.md §2, ADR 1237 D4): before a site is
-- rebuilt, goatbuilder import --hold holds each mesh peer of its extract as
-- a hold does, under kind netbird.rebuild_hold, subjects of the same shape,
-- with the import's hold group as the group the peer is kept in:
-- goat_netbird_rebuild_hold(peer, groups, hold group,
-- 'phoenix-import-hold:<extract SHA-256>'). The guards keep a peer out of a
-- group while a hold of either kind stands. goat_netbird_rebuild_release(peer,
-- 'phoenix-import:<validation record SHA-256>') cancels only the rebuild
-- holds this site holds and returns the groups to put the peer back into:
-- those no netbird.hold (an ADR 1089 probation hold) still keeps it out of.
--
-- Rollout: a kind added after the first release of this file is staged. A
-- site records a staged kind only while it is live there:
-- goat_revocation_kinds_reconcile, run by the installer with what every peer
-- reports, makes a staged kind live when every peer's copy of this file
-- accepts it, takes it out of live when one does not, and refuses outright
-- when a peer has a kind live that this copy does not accept. A peer with an
-- older copy would discard the row for good (its kind check refuses it, and
-- Spock discards the change). Rolling this file back to a copy without the
-- role kinds: run revocation-guard/netbird-role-caps-remove.sql first;
-- without the subject kind: revocation-guard/netbird-subject-remove.sql;
-- without the hold kind: revocation-guard/netbird-hold-remove.sql; without
-- the rebuild hold kind: revocation-guard/netbird-rebuild-hold-remove.sql.
--
-- Idempotent: safe to re-run. Requires the NetBird tables to exist (NetBird
-- creates them on first start), so it runs after the management service has
-- started once, alongside the Spock repset wiring.

-- Install and capture the existing state atomically. Refuse a busy database
-- rather than leave a gap between dropping and recreating its triggers.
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
LOCK TABLE public.setup_keys, public.users, public.peers IN SHARE ROW EXCLUSIVE MODE;

CREATE TABLE IF NOT EXISTS public.goat_revocations (
    id          uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    kind        text        NOT NULL CHECK (kind IN (
                    'netbird.setup_key',          -- setup_keys.revoked set
                    'netbird.setup_key.deleted',  -- setup_keys row deleted
                    'netbird.user',               -- users.blocked set
                    'netbird.peer.deleted')),     -- peers row deleted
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
  SELECT ARRAY['netbird.setup_key',                -- setup_keys.revoked set
               'netbird.setup_key.deleted',        -- setup_keys row deleted
               'netbird.user',                     -- users.blocked set
               'netbird.peer.deleted',             -- peers row deleted
               'netbird.user.role',                -- users.role capped at user
               'netbird.user.role.auditor',        -- users.role capped at auditor
               'netbird.user.role.network_admin',  -- users.role capped at network_admin
               'netbird.user.role.admin',          -- users.role capped at admin
               'netbird.subject',                  -- a name stem's peers and keys cut
               'netbird.hold',                     -- a peer held out of a group
               'netbird.rebuild_hold']             -- held out of a group for a site rebuild's comb
$$;
ALTER TABLE public.goat_revocations DROP CONSTRAINT IF EXISTS goat_revocations_kind_check;
-- NOT VALID: the ledger keeps every row, so a copy installed over a ledger
-- that holds a kind it does not list (a rollback) must not check old rows.
-- New rows are checked.
ALTER TABLE public.goat_revocations ADD CONSTRAINT goat_revocations_kind_check
  CHECK (kind = ANY (goat_revocation_kinds())) NOT VALID;

-- Staged kinds: recorded at this site only once marked live here. Local to
-- the site, never in a replication set.
CREATE OR REPLACE FUNCTION goat_netbird_role_kinds() RETURNS text[]
LANGUAGE sql IMMUTABLE AS $$
  SELECT ARRAY['netbird.user.role', 'netbird.user.role.auditor', 'netbird.user.role.network_admin',
               'netbird.user.role.admin']
$$;
CREATE OR REPLACE FUNCTION goat_revocation_staged_kinds() RETURNS text[]
LANGUAGE sql IMMUTABLE AS $$
  SELECT goat_netbird_role_kinds() || ARRAY['netbird.subject', 'netbird.hold', 'netbird.rebuild_hold']
$$;
CREATE TABLE IF NOT EXISTS public.goat_revocation_kinds_live (
    kind  text        PRIMARY KEY,
    at    timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor text        NOT NULL DEFAULT current_user
);
-- A staged kind counts only while this site's goat_revocation_apply acts on
-- it. An older copy of this file installed over this one (a rollback without
-- netbird-role-caps-remove.sql) replaces goat_revocation_apply and leaves the
-- role triggers and this function: the kinds then read as not live and not
-- accepted, so capture stops, a local demotion still saves, and each peer
-- stops recording them at its next reconcile.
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
-- peers: a JSON array with one object per peer, {"site": its name,
-- "accepts": its goat_revocation_kinds(), "live": its live staged kinds}
-- ([] each for a peer whose copy predates them, or has had the role caps
-- removed). Refuses when a peer has a kind live that this
-- copy does not accept. Otherwise each staged kind is live here exactly when
-- every peer accepts it. Returns the staged kinds live here.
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
-- What the installer reads from a peer for goat_revocation_kinds_reconcile.
CREATE OR REPLACE FUNCTION goat_revocation_kinds_report() RETURNS jsonb
LANGUAGE sql STABLE AS $$
  SELECT jsonb_build_object('site', nullif(current_setting('cluster_name', true), ''),
                            'accepts', to_jsonb(ARRAY(SELECT k FROM unnest(goat_revocation_kinds()) k
                                                       WHERE NOT (k = ANY (goat_revocation_staged_kinds()))
                                                          OR goat_revocation_kind_applies(k))),
                            'live', coalesce((SELECT jsonb_agg(kind ORDER BY kind) FROM public.goat_revocation_kinds_live
                                               WHERE goat_revocation_kind_applies(kind)), '[]'::jsonb))
$$;
DROP FUNCTION IF EXISTS goat_revocation_kind_enable(jsonb);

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

-- Insert-only. A mistaken revocation is undone by a reinstate row, never by
-- editing history.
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

-- NetBird's roles ordered by the permissions each holds
-- (management/server/permissions/roles): owner holds all; admin all but
-- account changes, so every other defined role's; auditor reads everything;
-- network_admin manages networks, groups and DNS; user and billing_admin
-- hold none. A role NetBird does not define is under owner only. a <= b when
-- b holds every permission a holds.
CREATE OR REPLACE FUNCTION goat_netbird_role_le(a text, b text) RETURNS boolean
LANGUAGE sql IMMUTABLE AS $$
  SELECT a = b OR a IN ('user', 'billing_admin') OR b = 'owner'
      OR (b = 'admin' AND a IN ('auditor', 'network_admin'))
$$;
-- The greatest role at or under both.
CREATE OR REPLACE FUNCTION goat_netbird_role_meet(a text, b text) RETURNS text
LANGUAGE sql IMMUTABLE AS $$
  SELECT CASE WHEN goat_netbird_role_le(a, b) THEN a WHEN goat_netbird_role_le(b, a) THEN b ELSE 'user' END
$$;
-- The role a role kind caps at, and the kind that caps at a role.
CREATE OR REPLACE FUNCTION goat_netbird_role_cap(p_kind text) RETURNS text
LANGUAGE sql IMMUTABLE AS $$
  SELECT CASE p_kind WHEN 'netbird.user.role.auditor' THEN 'auditor'
                     WHEN 'netbird.user.role.network_admin' THEN 'network_admin'
                     WHEN 'netbird.user.role.admin' THEN 'admin'
                     ELSE 'user' END
$$;
CREATE OR REPLACE FUNCTION goat_netbird_role_kind(p_role text) RETURNS text
LANGUAGE sql IMMUTABLE AS $$
  SELECT CASE p_role WHEN 'auditor' THEN 'netbird.user.role.auditor'
                     WHEN 'network_admin' THEN 'netbird.user.role.network_admin'
                     WHEN 'admin' THEN 'netbird.user.role.admin'
                     ELSE 'netbird.user.role' END
$$;

-- The explicit re-grant: cancels every role cap this site holds for the
-- user. Returns the number of kinds reinstated.
CREATE OR REPLACE FUNCTION goat_reinstate_netbird_role(p_user text, p_actor text) RETURNS integer
LANGUAGE plpgsql AS $$
DECLARE k text; n integer := 0;
BEGIN
  FOREACH k IN ARRAY goat_netbird_role_kinds() LOOP
    IF goat_revoked(k, p_user) THEN
      PERFORM goat_reinstate(k, p_user, p_actor);
      n := n + 1;
    END IF;
  END LOOP;
  RETURN n;
END $$;

-- The greatest role every standing cap on the user allows, or NULL when no
-- cap stands. netbird-admin-reconcile reads it to leave a held row unwritten.
CREATE OR REPLACE FUNCTION goat_netbird_role_ceiling(p_user text) RETURNS text
LANGUAGE plpgsql STABLE AS $$
DECLARE k text; c text;
BEGIN
  FOREACH k IN ARRAY goat_netbird_role_kinds() LOOP
    IF goat_revoked(k, p_user) THEN
      c := CASE WHEN c IS NULL THEN goat_netbird_role_cap(k) ELSE goat_netbird_role_meet(c, goat_netbird_role_cap(k)) END;
    END IF;
  END LOOP;
  RETURN c;
END $$;

-- Role caps act where users has the role and account_id columns NetBird
-- gives it.
CREATE OR REPLACE FUNCTION goat_netbird_users_have_roles() RETURNS boolean
LANGUAGE sql STABLE AS $$
  SELECT count(*) = 2 FROM pg_attribute
   WHERE attrelid = 'public.users'::regclass AND attname IN ('role', 'account_id') AND NOT attisdropped
$$;
-- A cap lowers an owner like any other role, so a demotion always holds. A
-- transfer of ownership to a user at one site that crosses that user's
-- demotion at another leaves the account with no owner at every site.
-- goat_netbird_role_report() lists every account without exactly one owner
-- (spock-drift-watch publishes it per peer, with an alert) and every user
-- held above a standing cap. NetBird refuses a transfer while an account has
-- no owner, so the repair is goat_netbird_set_owner, run at one site by the
-- privileged step goat-reinstate-netbird-role --set-owner: a person's
-- decision, since it cancels the user's caps.
CREATE OR REPLACE FUNCTION goat_netbird_set_owner(p_user text, p_actor text) RETURNS integer
LANGUAGE plpgsql AS $$
DECLARE u jsonb; acct text; n integer;
BEGIN
  IF NOT goat_netbird_users_have_roles() THEN
    RAISE EXCEPTION 'users has no role and account_id columns here';
  END IF;
  SELECT to_jsonb(x) INTO u FROM public.users x WHERE x.id = p_user FOR UPDATE;
  acct := u->>'account_id';
  IF acct IS NULL THEN
    RAISE EXCEPTION 'no NetBird user % here', p_user;
  END IF;
  -- NetBird never makes a service user owner, and a blocked owner cannot act.
  IF coalesce((u->>'is_service_user')::boolean, false) THEN
    RAISE EXCEPTION 'NetBird user % is a service user and cannot own the account', p_user;
  END IF;
  IF coalesce((u->>'blocked')::boolean, false) OR goat_revoked('netbird.user', p_user) THEN
    RAISE EXCEPTION 'NetBird user % is blocked; an owner must be able to act', p_user;
  END IF;
  PERFORM pg_advisory_xact_lock(hashtext('goat_netbird_set_owner'), hashtext(acct));
  IF EXISTS (SELECT 1 FROM public.users o WHERE o.account_id = acct AND o.role = 'owner') THEN
    RAISE EXCEPTION 'account % has an owner; NetBird moves ownership by a transfer', acct;
  END IF;
  n := goat_reinstate_netbird_role(p_user, p_actor);
  EXECUTE 'UPDATE public.users SET role = ''owner'' WHERE id = $1' USING p_user;
  RETURN n;
END $$;

CREATE OR REPLACE FUNCTION goat_netbird_role_report() RETURNS TABLE (account_id text, user_id text, finding text)
LANGUAGE plpgsql STABLE AS $$
BEGIN
  IF NOT goat_netbird_users_have_roles() THEN RETURN; END IF;
  RETURN QUERY EXECUTE $q$
    SELECT u.account_id, u.id, 'held above its role cap (' || u.role || ')'
      FROM public.users u
     WHERE EXISTS (SELECT 1 FROM unnest(goat_netbird_role_kinds()) k
                    WHERE goat_revoked(k, u.id) AND NOT goat_netbird_role_le(u.role, goat_netbird_role_cap(k)))
    UNION ALL
    SELECT a.account_id, NULL, a.owners || ' owners'
      FROM (SELECT u.account_id, count(*) FILTER (WHERE u.role = 'owner') AS owners
              FROM public.users u GROUP BY u.account_id) a
     WHERE a.owners <> 1
     ORDER BY 1, 2$q$;
END $$;

-- Subjects (rule X5). The subject guard and cut act where peers and
-- setup_keys have the name column NetBird gives them.
CREATE OR REPLACE FUNCTION goat_netbird_names_exist() RETURNS boolean
LANGUAGE sql STABLE AS $$
  SELECT count(*) = 2 FROM pg_attribute
   WHERE attrelid IN ('public.peers'::regclass, 'public.setup_keys'::regclass)
     AND attname = 'name' AND NOT attisdropped
$$;
-- Every stem a name can belong to: each prefix ending before a '-', and the
-- name itself.
CREATE OR REPLACE FUNCTION goat_netbird_name_stems(p_name text) RETURNS text[]
LANGUAGE sql IMMUTABLE AS $$
  SELECT array_append(ARRAY(SELECT left(p_name, i - 1) FROM generate_series(2, length(p_name)) i
                             WHERE substr(p_name, i, 1) = '-'), p_name)
$$;
-- A subject names one principal, in one of three forms: an operator stem
-- with a handle and a goatnet, a machine key stem, or an exact name.
CREATE OR REPLACE FUNCTION goat_netbird_subject_valid(p_stem text) RETURNS boolean
LANGUAGE sql IMMUTABLE AS $$
  SELECT coalesce(p_stem ~ '^peer-[^-[:space:]]+(-[^-[:space:]]+)+$'
               OR p_stem ~ '^machine-[^-[:space:]]+(-[^-[:space:]]+)*$'
               OR p_stem ~ '^=[^[:space:]]+$', false)
$$;
-- Whether a name belongs to a subject, by the name alone.
CREATE OR REPLACE FUNCTION goat_netbird_name_in_subject(p_name text, p_subject text) RETURNS boolean
LANGUAGE sql IMMUTABLE AS $$
  SELECT CASE WHEN left(p_subject, 1) = '=' THEN p_name = substr(p_subject, 2)
              ELSE p_name = p_subject OR left(p_name, length(p_subject) + 1) = p_subject || '-' END
$$;
-- Whether a key's or a peer's name belongs to a subject at this site. A
-- machine handle may contain '-', so the stem machine-gw also begins machine
-- gw-1's names. The portal names a machine's key machine-<handle> exactly and
-- its peers machine-<handle>-<host>, and gives a peer to the longest handle
-- it begins with (MatchMachineHandle, internal/access/graph.go); the machine
-- keys stored here are the list of handles. So a machine stem takes only the
-- key of its own name, and a peer only when no longer machine's key, revoked
-- or not, covers that peer's name.
-- plpgsql, so the body is not checked against setup_keys when it is created:
-- a store whose setup_keys has no name column installs it and never calls it.
CREATE OR REPLACE FUNCTION goat_netbird_row_in_subject(p_name text, p_subject text, p_is_key boolean)
RETURNS boolean
LANGUAGE plpgsql STABLE AS $$
BEGIN
  IF p_name IS NULL OR NOT goat_netbird_name_in_subject(p_name, p_subject) THEN RETURN false; END IF;
  IF left(p_subject, 8) <> 'machine-' OR p_name = p_subject THEN RETURN true; END IF;
  IF p_is_key THEN RETURN false; END IF;
  RETURN NOT EXISTS (SELECT 1 FROM public.setup_keys k
                      WHERE left(k.name, length(p_subject) + 1) = p_subject || '-'
                        AND goat_netbird_name_in_subject(p_name, k.name));
END $$;
-- The standing subject a key's or a peer's name belongs to here, or NULL.
DROP FUNCTION IF EXISTS goat_netbird_subject_of(text);
CREATE OR REPLACE FUNCTION goat_netbird_subject_of(p_name text, p_is_key boolean) RETURNS text
LANGUAGE sql STABLE AS $$
  SELECT r.subject_id FROM public.goat_revocations r
   WHERE p_name IS NOT NULL AND r.kind = 'netbird.subject' AND r.action = 'revoke'
     AND r.subject_id = ANY (goat_netbird_name_stems(p_name) || ('=' || p_name))
     AND goat_netbird_subject_valid(r.subject_id)
     AND goat_revoked('netbird.subject', r.subject_id)
     AND goat_netbird_row_in_subject(p_name, r.subject_id, p_is_key)
   ORDER BY length(r.subject_id) DESC LIMIT 1
$$;
-- A subject revoke names one principal, however it arrives (local,
-- replicated or imported): a row naming 'peer' would cut every operator.
-- NOT VALID, as the kind check; a row from before it is not acted on (the
-- apply and the guard skip it) and can still be reinstated.
ALTER TABLE public.goat_revocations DROP CONSTRAINT IF EXISTS goat_revocations_subject_check;
ALTER TABLE public.goat_revocations ADD CONSTRAINT goat_revocations_subject_check
  CHECK (kind <> 'netbird.subject' OR action <> 'revoke' OR goat_netbird_subject_valid(subject_id)) NOT VALID;

-- A hold or rebuild hold revoke names one peer and one group: <peer>/<group>
-- or <peer>/+<group>. NOT VALID, as the kind check.
ALTER TABLE public.goat_revocations DROP CONSTRAINT IF EXISTS goat_revocations_hold_check;
ALTER TABLE public.goat_revocations ADD CONSTRAINT goat_revocations_hold_check
  CHECK (kind NOT IN ('netbird.hold', 'netbird.rebuild_hold') OR action <> 'revoke'
         OR subject_id ~ '^[^/]+/\+?[^/+][^/]*$') NOT VALID;

-- Records the subject's revocation, once, and cuts its peers and keys at
-- this site. Recording a standing subject again re-runs the cut. Returns 1
-- when it recorded the subject, 0 when the subject already stood.
CREATE OR REPLACE FUNCTION goat_revoke_netbird_subject(p_stem text, p_actor text) RETURNS integer
LANGUAGE plpgsql AS $$
BEGIN
  IF current_setting('transaction_isolation') <> 'read committed' THEN
    RAISE EXCEPTION 'record a NetBird subject in a READ COMMITTED transaction: under %, the cut cannot see keys and peers that commit while it waits', current_setting('transaction_isolation');
  END IF;
  IF NOT goat_netbird_subject_valid(p_stem) THEN
    RAISE EXCEPTION 'NetBird subject % names no one principal: give peer-<handle>[-<org tag>]-<goatnet>, machine-<handle>, or =<exact name>', quote_literal(coalesce(p_stem, ''));
  END IF;
  IF NOT goat_netbird_names_exist() THEN
    RAISE EXCEPTION 'peers and setup_keys have no name column here; no subject can be recorded';
  END IF;
  IF NOT goat_revocation_kind_live('netbird.subject') THEN
    RAISE EXCEPTION 'revocation kind netbird.subject is not live at this site: every peer''s guard must accept it (spock-mesh-peering reconciles it)';
  END IF;
  IF NOT goat_revoked('netbird.subject', p_stem) THEN
    PERFORM goat_revoke('netbird.subject', p_stem, p_actor);
    -- The ledger insert's trigger has cut the subject here.
    RETURN 1;
  END IF;
  PERFORM goat_revocation_apply('netbird.subject', p_stem);
  RETURN 0;
END $$;

-- The portal's machine revoke (DELETE /api/machines/{anchor}, row P11)
-- records its machine here after CutMachine, in the forms the cut matches:
-- the key by exact name (=machine-<handle>, since one handle can begin
-- another's), the peers by the key stem (machine-<handle>, the match
-- CutMachine uses) and the bare handle (=<handle>, the peer name the mint
-- sets). Returns how many of the three it recorded; 0 when all stood.
-- The stem takes no other machine's key or peers (goat_netbird_row_in_subject).
-- SECURITY DEFINER so the portal's NetBird role needs EXECUTE on this and
-- goat_netbird_machine_revoked only, and no right on any table.
CREATE OR REPLACE FUNCTION goat_netbird_machine_subjects(p_handle text) RETURNS text[]
LANGUAGE sql IMMUTABLE AS $$
  SELECT ARRAY['=machine-' || p_handle, 'machine-' || p_handle, '=' || p_handle]
$$;
CREATE OR REPLACE FUNCTION goat_revoke_netbird_machine(p_handle text, p_actor text) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE s text; n integer := 0;
BEGIN
  IF p_handle IS NULL OR NOT goat_netbird_subject_valid('machine-' || p_handle) THEN
    RAISE EXCEPTION 'machine handle % names no one machine', quote_literal(coalesce(p_handle, ''));
  END IF;
  FOREACH s IN ARRAY goat_netbird_machine_subjects(p_handle) LOOP
    n := n + goat_revoke_netbird_subject(s, p_actor);
  END LOOP;
  RETURN n;
END $$;
-- Whether this machine's own subjects stand revoked here: the portal's mint
-- asks before it mints a key named machine-<handle>, and refuses. Only the
-- machine's own three forms count: gw's revocation must not read as gw-1's.
CREATE OR REPLACE FUNCTION goat_netbird_machine_revoked(p_handle text) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
  SELECT EXISTS (SELECT 1 FROM unnest(goat_netbird_machine_subjects(p_handle)) s
                  WHERE goat_revoked('netbird.subject', s))
$$;
REVOKE ALL ON FUNCTION goat_revoke_netbird_machine(text, text) FROM PUBLIC;
REVOKE ALL ON FUNCTION goat_netbird_machine_revoked(text) FROM PUBLIC;

-- Holds (rule X6), where NetBird keeps group membership in group_peers.
CREATE OR REPLACE FUNCTION goat_netbird_group_peers_exist() RETURNS boolean
LANGUAGE sql STABLE AS $$
  SELECT count(*) = 2 FROM pg_attribute
   WHERE attrelid = to_regclass('public.group_peers') AND attname IN ('group_id', 'peer_id') AND NOT attisdropped
$$;
-- Every standing hold subject of the peer at this site, held-out groups
-- as <group id>, the probation group as +<group id>.
CREATE OR REPLACE FUNCTION goat_netbird_hold_subjects_of(p_kind text, p_peer text) RETURNS text[]
LANGUAGE sql STABLE AS $$
  SELECT coalesce(array_agg(DISTINCT substr(r.subject_id, length(p_peer) + 2) ORDER BY substr(r.subject_id, length(p_peer) + 2)), '{}')
    FROM public.goat_revocations r
   WHERE r.kind = p_kind AND r.action = 'revoke'
     AND left(r.subject_id, length(p_peer) + 1) = p_peer || '/'
     AND goat_revoked(p_kind, r.subject_id)
$$;
CREATE OR REPLACE FUNCTION goat_netbird_hold_subjects(p_peer text) RETURNS text[]
LANGUAGE sql STABLE AS $$ SELECT goat_netbird_hold_subjects_of('netbird.hold', p_peer) $$;
-- Puts the peer in the group here when both exist, the account taken from
-- the peer (NetBird's peers.account_id) or else the group. Returns rows written.
CREATE OR REPLACE FUNCTION goat_netbird_hold_place(p_peer text, p_group text) RETURNS integer
LANGUAGE plpgsql AS $$
DECLARE acct text; n integer := 0;
BEGIN
  IF to_regclass('public.peers') IS NULL THEN
    RETURN 0;
  END IF;
  IF EXISTS (SELECT 1 FROM pg_attribute WHERE attrelid = 'public.peers'::regclass AND attname = 'account_id' AND NOT attisdropped) THEN
    EXECUTE 'SELECT account_id FROM public.peers WHERE id = $1' INTO acct USING p_peer;
  ELSIF to_regclass('public.groups') IS NOT NULL THEN
    EXECUTE 'SELECT account_id FROM public.groups WHERE id = $1' INTO acct USING p_group;
  END IF;
  IF acct IS NULL THEN
    RETURN 0;
  END IF;
  IF to_regclass('public.groups') IS NOT NULL THEN
    EXECUTE 'SELECT 1 FROM public.groups WHERE id = $1' INTO n USING p_group;
    IF n IS NULL THEN
      RETURN 0;
    END IF;
  END IF;
  INSERT INTO public.group_peers (account_id, group_id, peer_id) VALUES (acct, p_group, p_peer) ON CONFLICT DO NOTHING;
  GET DIAGNOSTICS n = ROW_COUNT;
  RETURN n;
END $$;
-- The groups a standing hold keeps the peer out of, at this site.
CREATE OR REPLACE FUNCTION goat_netbird_holds(p_peer text) RETURNS text[]
LANGUAGE sql STABLE AS $$
  SELECT coalesce(array_agg(g ORDER BY g), '{}')
    FROM unnest(goat_netbird_hold_subjects(p_peer)) g WHERE left(g, 1) <> '+'
$$;
DROP FUNCTION IF EXISTS goat_netbird_hold(text, text[], text);
-- Records the peer's hold out of each group and in the probation group, and
-- moves it here. Returns the number of held groups recorded.
CREATE OR REPLACE FUNCTION goat_netbird_hold(p_peer text, p_groups text[], p_hold_group text, p_actor text) RETURNS integer
LANGUAGE plpgsql AS $$
DECLARE g text; n integer := 0;
BEGIN
  IF current_setting('transaction_isolation') <> 'read committed' THEN
    RAISE EXCEPTION 'record a NetBird hold in a READ COMMITTED transaction: under %, it cannot see group saves that commit while it waits', current_setting('transaction_isolation');
  END IF;
  IF coalesce(p_peer, '') = '' OR position('/' IN p_peer) > 0 THEN
    RAISE EXCEPTION 'a hold names one NetBird peer id, got %', quote_literal(coalesce(p_peer, ''));
  END IF;
  IF coalesce(cardinality(p_groups), 0) = 0
     OR EXISTS (SELECT 1 FROM unnest(p_groups) x WHERE coalesce(x, '') = '' OR position('/' IN x) > 0 OR left(x, 1) = '+') THEN
    RAISE EXCEPTION 'a hold names the NetBird group ids the peer is held out of, got %', coalesce(p_groups::text, 'none');
  END IF;
  IF coalesce(p_hold_group, '') = '' OR position('/' IN p_hold_group) > 0 OR left(p_hold_group, 1) = '+'
     OR p_hold_group = ANY (p_groups) THEN
    RAISE EXCEPTION 'a hold names the NetBird probation group id the peer is kept in, not one it is held out of, got %', quote_literal(coalesce(p_hold_group, ''));
  END IF;
  IF NOT goat_netbird_group_peers_exist() THEN
    RAISE EXCEPTION 'no group_peers table here; no hold can be recorded';
  END IF;
  IF NOT goat_revocation_kind_live('netbird.hold') THEN
    RAISE EXCEPTION 'revocation kind netbird.hold is not live at this site: every peer''s guard must accept it (spock-mesh-peering reconciles it)';
  END IF;
  PERFORM goat_netbird_peer_lock(p_peer);
  -- NetBird locks a group row FOR UPDATE before writing group_peers; take
  -- the rows of every named group first, in the same order, so recording
  -- does not deadlock with a group write in flight.
  IF to_regclass('public.groups') IS NOT NULL THEN
    EXECUTE 'SELECT 1 FROM public.groups WHERE id = ANY ($1) ORDER BY id FOR KEY SHARE'
      USING p_groups || p_hold_group;
  END IF;
  FOR g IN SELECT DISTINCT x FROM unnest(p_groups) x ORDER BY 1 LOOP
    PERFORM goat_revoke('netbird.hold', p_peer || '/' || g, p_actor);
    n := n + 1;
  END LOOP;
  PERFORM goat_revoke('netbird.hold', p_peer || '/+' || p_hold_group, p_actor);
  RETURN n;
END $$;
-- One hold or release of a peer at a time, of either kind (netbird.hold,
-- netbird.rebuild_hold), until the transaction ends. Two releases of different
-- kinds for one peer would otherwise each read the other's hold as standing:
-- neither would return a group both kept the peer out of, and the guard drops
-- each restore while the other's hold stands. Holds take the lock too, so a
-- release sees every hold made here before it. Run under READ COMMITTED,
-- so the reads after the lock see what committed while this one waited.
-- The lock is this site's only. It has no REVOKE: goat_netbird_hold and
-- goat_netbird_hold_release run with their caller's rights, so it has their callers.
CREATE OR REPLACE FUNCTION goat_netbird_peer_lock(p_peer text) RETURNS void
LANGUAGE plpgsql AS $$
BEGIN
  IF current_setting('transaction_isolation') <> 'read committed' THEN
    RAISE EXCEPTION 'hold or release a NetBird peer in a READ COMMITTED transaction: under %, it cannot see a hold or release that commits while it waits', current_setting('transaction_isolation');
  END IF;
  PERFORM pg_advisory_xact_lock(hashtext('goat_netbird_peer_lock'), hashtext(coalesce(p_peer, '')));
END $$;
-- The peer's standing holds of a kind at this site, read once: each subject
-- (<group id> or +<group id>, as goat_netbird_hold_subjects_of) with the ids
-- of its revoke events that no reinstate cancels.
CREATE OR REPLACE FUNCTION goat_netbird_hold_events_of(p_kind text, p_peer text)
RETURNS TABLE (sub text, ids uuid[]) LANGUAGE sql STABLE AS $$
  SELECT substr(r.subject_id, length(p_peer) + 2), array_agg(r.id ORDER BY r.id)
    FROM public.goat_revocations r
   WHERE r.kind = p_kind AND r.action = 'revoke'
     AND left(r.subject_id, length(p_peer) + 1) = p_peer || '/'
     AND NOT EXISTS (
       SELECT 1 FROM public.goat_revocations c
        WHERE c.kind = p_kind AND c.subject_id = r.subject_id AND c.action = 'reinstate'
          AND r.id = ANY (c.cancels))
   GROUP BY 1
$$;
-- Cancels exactly the hold events of the peer it read (goat_netbird_hold_events_of)
-- and returns their subjects. It never calls goat_reinstate, which reads the
-- subject's events again when it writes: a hold of the same subject that
-- replicated in after the read would be cancelled with them. A hold that lands
-- after the read stands, so the guard keeps the peer out.
CREATE OR REPLACE FUNCTION goat_netbird_hold_cancel_read(p_kind text, p_peer text, p_actor text) RETURNS text[]
LANGUAGE plpgsql AS $$
DECLARE ev record; subs text[] := '{}';
BEGIN
  -- One query, one snapshot: the loop's cursor does not see a hold that
  -- commits while the cancels are written.
  FOR ev IN SELECT e.sub, e.ids FROM goat_netbird_hold_events_of(p_kind, p_peer) e ORDER BY e.sub LOOP
    INSERT INTO public.goat_revocations (kind, subject_id, action, actor, cancels)
    VALUES (p_kind, p_peer || '/' || ev.sub, 'reinstate', p_actor, ev.ids);
    subs := subs || ev.sub;
  END LOOP;
  RETURN subs;
END $$;
-- The release: cancels the holds of the peer this site holds now and returns
-- the groups they kept it out of. It reads the peer's holds once, after the
-- peer's lock (goat_netbird_peer_lock), and cancels only the hold events that
-- read found, so it returns every hold it cancels, sees a hold or release of
-- the peer that ran first here, and leaves standing a hold replicated in
-- after its read.
CREATE OR REPLACE FUNCTION goat_netbird_hold_release(p_peer text, p_actor text) RETURNS text[]
LANGUAGE plpgsql AS $$
DECLARE subs text[];
BEGIN
  PERFORM goat_netbird_peer_lock(p_peer);
  subs := goat_netbird_hold_cancel_read('netbird.hold', p_peer, p_actor);
  RETURN (SELECT coalesce(array_agg(x ORDER BY x), '{}') FROM unnest(subs) x WHERE left(x, 1) <> '+');
END $$;

-- A site rebuild's hold and release of a mesh peer (phoenix-import.md §2),
-- run by goatbuilder import at the hub. Same rules as goat_netbird_hold,
-- under kind netbird.rebuild_hold, with the import's hold group; the actor
-- names the extract. The release cancels only the rebuild holds this site
-- holds and returns the groups they kept the peer out of that no standing
-- netbird.hold still keeps it out of; the import puts the peer back into
-- those and takes it out of its hold group.
CREATE OR REPLACE FUNCTION goat_netbird_rebuild_hold(p_peer text, p_groups text[], p_hold_group text, p_actor text) RETURNS integer
LANGUAGE plpgsql AS $$
DECLARE g text; n integer := 0;
BEGIN
  IF p_actor IS NULL OR p_actor !~ '^phoenix-import-hold:[0-9a-f]{64}$' THEN
    RAISE EXCEPTION 'a rebuild hold names the extract it holds for: phoenix-import-hold:<extract SHA-256>, got %', quote_literal(coalesce(p_actor, ''));
  END IF;
  IF current_setting('transaction_isolation') <> 'read committed' THEN
    RAISE EXCEPTION 'record a NetBird rebuild hold in a READ COMMITTED transaction: under %, it cannot see group saves that commit while it waits', current_setting('transaction_isolation');
  END IF;
  IF coalesce(p_peer, '') = '' OR position('/' IN p_peer) > 0 THEN
    RAISE EXCEPTION 'a rebuild hold names one NetBird peer id, got %', quote_literal(coalesce(p_peer, ''));
  END IF;
  IF EXISTS (SELECT 1 FROM unnest(coalesce(p_groups, '{}')) x WHERE coalesce(x, '') = '' OR position('/' IN x) > 0 OR left(x, 1) = '+') THEN
    RAISE EXCEPTION 'a rebuild hold names the NetBird group ids the peer is held out of, got %', coalesce(p_groups::text, 'none');
  END IF;
  IF coalesce(p_hold_group, '') = '' OR position('/' IN p_hold_group) > 0 OR left(p_hold_group, 1) = '+'
     OR p_hold_group = ANY (coalesce(p_groups, '{}')) THEN
    RAISE EXCEPTION 'a rebuild hold names the import''s hold group id the peer is kept in, not one it is held out of, got %', quote_literal(coalesce(p_hold_group, ''));
  END IF;
  IF NOT goat_netbird_group_peers_exist() THEN
    RAISE EXCEPTION 'no group_peers table here; no rebuild hold can be recorded';
  END IF;
  IF NOT goat_revocation_kind_live('netbird.rebuild_hold') THEN
    RAISE EXCEPTION 'revocation kind netbird.rebuild_hold is not live at this site: every peer''s guard must accept it (spock-mesh-peering reconciles it)';
  END IF;
  PERFORM goat_netbird_peer_lock(p_peer);
  IF to_regclass('public.groups') IS NOT NULL THEN
    EXECUTE 'SELECT 1 FROM public.groups WHERE id = ANY ($1) ORDER BY id FOR KEY SHARE'
      USING coalesce(p_groups, '{}') || p_hold_group;
  END IF;
  FOR g IN SELECT DISTINCT x FROM unnest(coalesce(p_groups, '{}')) x ORDER BY 1 LOOP
    PERFORM goat_revoke('netbird.rebuild_hold', p_peer || '/' || g, p_actor);
    n := n + 1;
  END LOOP;
  PERFORM goat_revoke('netbird.rebuild_hold', p_peer || '/+' || p_hold_group, p_actor);
  RETURN n;
END $$;
REVOKE ALL ON FUNCTION goat_netbird_rebuild_hold(text, text[], text, text) FROM PUBLIC;

CREATE OR REPLACE FUNCTION goat_netbird_rebuild_release(p_peer text, p_actor text) RETURNS text[]
LANGUAGE plpgsql AS $$
DECLARE subs text[]; gs text[];
BEGIN
  IF p_actor IS NULL OR p_actor !~ '^phoenix-import:[0-9a-f]{64}$' THEN
    RAISE EXCEPTION 'a rebuild release names its validation record: phoenix-import:<validation record SHA-256>, got %', quote_literal(coalesce(p_actor, ''));
  END IF;
  PERFORM goat_netbird_peer_lock(p_peer);
  -- Under the peer's lock, cancel only the rebuild hold events read once
  -- (goat_netbird_hold_cancel_read); the groups of those holds are
  -- returned, less any a standing netbird.hold still covers.
  subs := goat_netbird_hold_cancel_read('netbird.rebuild_hold', p_peer, p_actor);
  SELECT coalesce(array_agg(x ORDER BY x), '{}') INTO gs
    FROM unnest(subs) x
   WHERE left(x, 1) <> '+' AND NOT goat_revoked('netbird.hold', p_peer || '/' || x);
  RETURN gs;
END $$;
REVOKE ALL ON FUNCTION goat_netbird_rebuild_release(text, text) FROM PUBLIC;

-- Apply one revocation to this site's copy. Returns rows changed.
CREATE OR REPLACE FUNCTION goat_revocation_apply(p_kind text, p_subject text) RETURNS integer
LANGUAGE plpgsql AS $$
DECLARE n integer := 0; m integer;
BEGIN
  IF NOT goat_revoked(p_kind, p_subject) THEN RETURN 0; END IF;
  CASE p_kind
    WHEN 'netbird.setup_key' THEN
      UPDATE public.setup_keys SET revoked = true WHERE id = p_subject AND NOT revoked;
      GET DIAGNOSTICS n = ROW_COUNT;
    WHEN 'netbird.setup_key.deleted' THEN
      DELETE FROM public.setup_keys WHERE id = p_subject;
      GET DIAGNOSTICS n = ROW_COUNT;
    WHEN 'netbird.user' THEN
      UPDATE public.users SET blocked = true WHERE id = p_subject AND NOT blocked;
      GET DIAGNOSTICS n = ROW_COUNT;
      UPDATE public.peers SET peer_status_login_expired = true
       WHERE user_id = p_subject AND NOT peer_status_login_expired;
      GET DIAGNOSTICS m = ROW_COUNT; n := n + m;
    WHEN 'netbird.peer.deleted' THEN
      DELETE FROM public.peers WHERE id = p_subject;
      GET DIAGNOSTICS n = ROW_COUNT;
    WHEN 'netbird.user.role', 'netbird.user.role.auditor', 'netbird.user.role.network_admin',
         'netbird.user.role.admin' THEN
      IF goat_netbird_users_have_roles() THEN
        -- Correcting the row to the cap is not a new decision: capture skips it.
        PERFORM set_config('goat.revocation_applying', 'on', true);
        EXECUTE 'UPDATE public.users u SET role = goat_netbird_role_meet(u.role, $2)
                  WHERE u.id = $1 AND NOT goat_netbird_role_le(u.role, $2)'
          USING p_subject, goat_netbird_role_cap(p_kind);
        GET DIAGNOSTICS n = ROW_COUNT;
        PERFORM set_config('goat.revocation_applying', 'off', true);
      END IF;
    WHEN 'netbird.subject' THEN
      IF goat_netbird_names_exist() AND goat_netbird_subject_valid(p_subject) THEN
        -- Wait for peers and keys being written to commit, and hold new ones
        -- off until this commits; the guard then sees the subject.
        LOCK TABLE public.peers, public.setup_keys IN SHARE ROW EXCLUSIVE MODE;
        EXECUTE 'DELETE FROM public.peers WHERE goat_netbird_row_in_subject(name, $1, false)'
          USING p_subject;
        GET DIAGNOSTICS n = ROW_COUNT;
        EXECUTE 'UPDATE public.setup_keys SET revoked = true
                  WHERE goat_netbird_row_in_subject(name, $1, true) AND NOT revoked'
          USING p_subject;
        GET DIAGNOSTICS m = ROW_COUNT; n := n + m;
      END IF;
    WHEN 'netbird.hold', 'netbird.rebuild_hold' THEN
      -- A probation subject (<peer>/+<group>) puts the peer in that group
      -- here when the peer and the group exist, so a site that took the
      -- lane's row out before the hold arrived holds it again.
      IF goat_netbird_group_peers_exist() AND position('/+' IN p_subject) > 1 THEN
        -- NetBird locks the group row FOR UPDATE before writing group_peers;
        -- take the row first, in the same order, so the two do not deadlock.
        IF to_regclass('public.groups') IS NOT NULL THEN
          EXECUTE 'SELECT 1 FROM public.groups WHERE id = $1 FOR KEY SHARE'
            USING substr(p_subject, position('/+' IN p_subject) + 2);
        END IF;
        LOCK TABLE public.group_peers IN SHARE ROW EXCLUSIVE MODE;
        n := goat_netbird_hold_place(split_part(p_subject, '/+', 1), substr(p_subject, position('/+' IN p_subject) + 2));
      ELSIF goat_netbird_group_peers_exist() AND position('/' IN p_subject) > 1 THEN
        -- Wait for group saves in flight to commit, and hold new ones off
        -- until this commits; the guard then sees the hold.
        LOCK TABLE public.group_peers IN SHARE ROW EXCLUSIVE MODE;
        EXECUTE 'DELETE FROM public.group_peers WHERE peer_id = $1 AND group_id = $2'
          USING split_part(p_subject, '/', 1), substr(p_subject, position('/' IN p_subject) + 1);
        GET DIAGNOSTICS n = ROW_COUNT;
      END IF;
    ELSE
      -- A kind this copy accepts but does not act on.
      n := 0;
  END CASE;
  RETURN n;
END $$;

-- Backstop: re-apply every standing revocation. Returns rows changed; 0 on a
-- converged site.
CREATE OR REPLACE FUNCTION goat_revocation_sweep() RETURNS integer
LANGUAGE plpgsql AS $$
DECLARE r record; n integer := 0;
BEGIN
  FOR r IN SELECT DISTINCT kind, subject_id FROM public.goat_revocations LOOP
    n := n + goat_revocation_apply(r.kind, r.subject_id);
  END LOOP;
  RETURN n;
END $$;

-- 4. RE-APPLY when a ledger row lands (local insert or Spock apply).
CREATE OR REPLACE FUNCTION goat_revocations_on_insert() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  PERFORM goat_revocation_apply(NEW.kind, NEW.subject_id);
  RETURN NULL;
END $$;
DROP TRIGGER IF EXISTS goat_revocations_on_insert ON public.goat_revocations;
CREATE TRIGGER goat_revocations_on_insert AFTER INSERT ON public.goat_revocations
  FOR EACH ROW EXECUTE FUNCTION goat_revocations_on_insert();
ALTER TABLE public.goat_revocations ENABLE ALWAYS TRIGGER goat_revocations_on_insert;

-- 1. CAPTURE (origin-only: NetBird's own writes at this site).
CREATE OR REPLACE FUNCTION goat_capture_setup_keys() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN
    IF NOT goat_revoked('netbird.setup_key.deleted', OLD.id) THEN
      PERFORM goat_revoke('netbird.setup_key.deleted', OLD.id, 'netbird');
    END IF;
  ELSIF NEW.revoked AND NOT OLD.revoked AND NOT goat_revoked('netbird.setup_key', NEW.id) THEN
    PERFORM goat_revoke('netbird.setup_key', NEW.id, 'netbird');
  END IF;
  RETURN NULL;
END $$;
DROP TRIGGER IF EXISTS goat_capture ON public.setup_keys;
CREATE TRIGGER goat_capture AFTER UPDATE OF revoked OR DELETE ON public.setup_keys
  FOR EACH ROW EXECUTE FUNCTION goat_capture_setup_keys();

CREATE OR REPLACE FUNCTION goat_capture_users() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.blocked AND NOT OLD.blocked AND NOT goat_revoked('netbird.user', NEW.id) THEN
    PERFORM goat_revoke('netbird.user', NEW.id, 'netbird');
  END IF;
  RETURN NULL;
END $$;
DROP TRIGGER IF EXISTS goat_capture ON public.users;
CREATE TRIGGER goat_capture AFTER UPDATE OF blocked ON public.users
  FOR EACH ROW EXECUTE FUNCTION goat_capture_users();

CREATE OR REPLACE FUNCTION goat_capture_peers() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF NOT goat_revoked('netbird.peer.deleted', OLD.id) THEN
    PERFORM goat_revoke('netbird.peer.deleted', OLD.id, 'netbird');
  END IF;
  RETURN NULL;
END $$;
DROP TRIGGER IF EXISTS goat_capture ON public.peers;
CREATE TRIGGER goat_capture AFTER DELETE ON public.peers
  FOR EACH ROW EXECUTE FUNCTION goat_capture_peers();

-- 3. GUARD (ALWAYS: local writes and Spock apply).
CREATE OR REPLACE FUNCTION goat_guard_setup_keys() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF goat_revoked('netbird.setup_key.deleted', NEW.id) THEN RETURN NULL; END IF;
  IF goat_revoked('netbird.setup_key', NEW.id) THEN NEW.revoked := true; END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS goat_guard ON public.setup_keys;
CREATE TRIGGER goat_guard BEFORE INSERT OR UPDATE ON public.setup_keys
  FOR EACH ROW EXECUTE FUNCTION goat_guard_setup_keys();
ALTER TABLE public.setup_keys ENABLE ALWAYS TRIGGER goat_guard;

CREATE OR REPLACE FUNCTION goat_guard_users() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF goat_revoked('netbird.user', NEW.id) THEN NEW.blocked := true; END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS goat_guard ON public.users;
CREATE TRIGGER goat_guard BEFORE INSERT OR UPDATE ON public.users
  FOR EACH ROW EXECUTE FUNCTION goat_guard_users();
ALTER TABLE public.users ENABLE ALWAYS TRIGGER goat_guard;

CREATE OR REPLACE FUNCTION goat_guard_peers() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF goat_revoked('netbird.peer.deleted', NEW.id) THEN RETURN NULL; END IF;
  IF NEW.user_id IS NOT NULL AND NEW.user_id <> '' AND goat_revoked('netbird.user', NEW.user_id) THEN
    NEW.peer_status_login_expired := true;
  END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS goat_guard ON public.peers;
CREATE TRIGGER goat_guard BEFORE INSERT OR UPDATE ON public.peers
  FOR EACH ROW EXECUTE FUNCTION goat_guard_peers();
ALTER TABLE public.peers ENABLE ALWAYS TRIGGER goat_guard;

-- Role caps, where users has a role and an account_id column. Two triggers on
-- users, and no trigger re-grants: only goat_reinstate_netbird_role does.
--   goat_guard_role    BEFORE, ALWAYS: a user's row is written with the
--                      greatest role under every standing cap, an owner's
--                      included. A local update making a capped
--                      user owner is refused: NetBird saves a transfer in
--                      one transaction, so it fails whole (a login's
--                      whole-row save racing that transfer fails too). A
--                      role change it lowers is noted, with the role asked
--                      for, for capture.
--   goat_capture_role  AFTER, origin-only: a local change of the role to one
--                      not holding every permission of the old role appends
--                      a revoke capping the user at the role the writer
--                      asked for, once that kind is live here. Not for the
--                      re-apply's correction.
DO $$
BEGIN
  IF NOT goat_netbird_users_have_roles() THEN
    RETURN;
  END IF;
  CREATE OR REPLACE FUNCTION goat_guard_users_role() RETURNS trigger
  LANGUAGE plpgsql AS $f$
  DECLARE k text; asked text := NEW.role; capped text := NEW.role;
  BEGIN
    FOREACH k IN ARRAY goat_netbird_role_kinds() LOOP
      IF goat_revoked(k, NEW.id) THEN
        capped := goat_netbird_role_meet(capped, goat_netbird_role_cap(k));
      END IF;
    END LOOP;
    IF capped IS NOT DISTINCT FROM asked THEN RETURN NEW; END IF;
    IF TG_OP = 'UPDATE' AND asked = 'owner' AND OLD.role IS DISTINCT FROM 'owner'
       AND current_setting('session_replication_role') <> 'replica' THEN
      RAISE EXCEPTION 'NetBird user % holds a revocation cap on its role; reinstate it (goat-reinstate-netbird-role, or goat_netbird_set_owner for an account with no owner) before making it owner', NEW.id;
    END IF;
    NEW.role := capped;
    IF TG_OP = 'UPDATE' AND asked IS DISTINCT FROM OLD.role
       AND current_setting('session_replication_role') <> 'replica' THEN
      PERFORM set_config('goat.role_asked',
                         (coalesce(nullif(current_setting('goat.role_asked', true), ''), '{}')::jsonb
                          || jsonb_build_object(NEW.id, asked))::text, true);
    END IF;
    RETURN NEW;
  END $f$;
  DROP TRIGGER IF EXISTS goat_guard_role ON public.users;
  CREATE TRIGGER goat_guard_role BEFORE INSERT OR UPDATE ON public.users
    FOR EACH ROW EXECUTE FUNCTION goat_guard_users_role();
  ALTER TABLE public.users ENABLE ALWAYS TRIGGER goat_guard_role;

  CREATE OR REPLACE FUNCTION goat_capture_users_role() RETURNS trigger
  LANGUAGE plpgsql AS $f$
  DECLARE noted jsonb := coalesce(nullif(current_setting('goat.role_asked', true), ''), '{}')::jsonb;
          decided text := coalesce(noted->>NEW.id, NEW.role);
          k text := goat_netbird_role_kind(decided);
  BEGIN
    IF noted ? NEW.id THEN
      PERFORM set_config('goat.role_asked', (noted - NEW.id)::text, true);
    END IF;
    IF current_setting('goat.revocation_applying', true) IS DISTINCT FROM 'on'
       AND NOT goat_netbird_role_le(OLD.role, decided)
       AND goat_revocation_kind_live(k) AND NOT goat_revoked(k, NEW.id) THEN
      PERFORM goat_revoke(k, NEW.id, 'netbird');
    END IF;
    RETURN NULL;
  END $f$;
  DROP TRIGGER IF EXISTS goat_capture_role ON public.users;
  CREATE TRIGGER goat_capture_role AFTER UPDATE OF role ON public.users
    FOR EACH ROW EXECUTE FUNCTION goat_capture_users_role();
END $$;
-- Subject guard, where peers and setup_keys have a name column. BEFORE,
-- ALWAYS, on both tables. A local insert of a standing subject's peer or key,
-- or a local rename into it, is refused. Any other write of one is kept from
-- bringing it back: a key is written revoked, a peer's write is dropped (the
-- revocation's arrival deletes it at the site that made it).
DO $$
BEGIN
  IF NOT goat_netbird_names_exist() THEN
    RETURN;
  END IF;
  CREATE OR REPLACE FUNCTION goat_guard_subject() RETURNS trigger
  LANGUAGE plpgsql AS $f$
  DECLARE s text;
  BEGIN
    IF NOT EXISTS (SELECT 1 FROM public.goat_revocations WHERE kind = 'netbird.subject')
       OR NOT goat_revocation_kind_applies('netbird.subject') THEN
      RETURN NEW;
    END IF;
    s := goat_netbird_subject_of(NEW.name, TG_TABLE_NAME = 'setup_keys');
    IF s IS NULL THEN RETURN NEW; END IF;
    IF current_setting('session_replication_role') <> 'replica'
       AND (TG_OP = 'INSERT' OR NEW.name IS DISTINCT FROM OLD.name) THEN
      RAISE EXCEPTION 'NetBird name % belongs to subject %, which is revoked; reinstate it (goat_reinstate(''netbird.subject'', ...)) first', NEW.name, s;
    END IF;
    IF TG_TABLE_NAME = 'setup_keys' THEN
      NEW.revoked := true;
      RETURN NEW;
    END IF;
    RETURN NULL;
  END $f$;
  DROP TRIGGER IF EXISTS goat_guard_subject ON public.setup_keys;
  CREATE TRIGGER goat_guard_subject BEFORE INSERT OR UPDATE ON public.setup_keys
    FOR EACH ROW EXECUTE FUNCTION goat_guard_subject();
  ALTER TABLE public.setup_keys ENABLE ALWAYS TRIGGER goat_guard_subject;
  DROP TRIGGER IF EXISTS goat_guard_subject ON public.peers;
  CREATE TRIGGER goat_guard_subject BEFORE INSERT OR UPDATE ON public.peers
    FOR EACH ROW EXECUTE FUNCTION goat_guard_subject();
  ALTER TABLE public.peers ENABLE ALWAYS TRIGGER goat_guard_subject;
END $$;

-- Hold guards, where group_peers exists, both enabled ALWAYS. Each stands
-- down while no hold is recorded, or when the apply no longer acts on the
-- kind (an older copy installed over this one). goat_guard_hold, BEFORE: a
-- write putting a peer in a group a standing hold keeps it out of is
-- dropped. goat_guard_hold_keep, a constraint trigger deferred to commit: a
-- deleted or moved row of a peer's probation group is written back while that hold
-- stands and the peer and the group still exist. Deferred, so a whole-group
-- save that deletes every member and writes the list again, and a peer or
-- group delete, act as written.
CREATE OR REPLACE FUNCTION goat_netbird_hold_enforced() RETURNS boolean
LANGUAGE sql STABLE AS $$
  SELECT EXISTS (SELECT 1 FROM public.goat_revocations WHERE kind = 'netbird.hold')
     AND goat_revocation_kind_applies('netbird.hold')
$$;
-- Whether a standing hold of either kind names the subject, each only where
-- this site's apply acts on its kind.
CREATE OR REPLACE FUNCTION goat_netbird_held(p_subject text) RETURNS boolean
LANGUAGE sql STABLE AS $$
  SELECT (goat_netbird_hold_enforced() AND goat_revoked('netbird.hold', p_subject))
      OR (EXISTS (SELECT 1 FROM public.goat_revocations WHERE kind = 'netbird.rebuild_hold')
          AND goat_revocation_kind_applies('netbird.rebuild_hold')
          AND goat_revoked('netbird.rebuild_hold', p_subject))
$$;
DO $$
BEGIN
  IF NOT goat_netbird_group_peers_exist() THEN
    RETURN;
  END IF;
  CREATE OR REPLACE FUNCTION goat_guard_hold() RETURNS trigger
  LANGUAGE plpgsql AS $f$
  BEGIN
    IF goat_netbird_held(NEW.peer_id || '/' || NEW.group_id) THEN
      RETURN NULL;
    END IF;
    RETURN NEW;
  END $f$;
  DROP TRIGGER IF EXISTS goat_guard_hold ON public.group_peers;
  CREATE TRIGGER goat_guard_hold BEFORE INSERT OR UPDATE ON public.group_peers
    FOR EACH ROW EXECUTE FUNCTION goat_guard_hold();
  ALTER TABLE public.group_peers ENABLE ALWAYS TRIGGER goat_guard_hold;

  CREATE OR REPLACE FUNCTION goat_guard_hold_keep() RETURNS trigger
  LANGUAGE plpgsql AS $f$
  DECLARE peer_there boolean := true; group_there boolean := true;
  BEGIN
    IF NOT goat_netbird_held(OLD.peer_id || '/+' || OLD.group_id) THEN
      RETURN NULL;
    END IF;
    IF to_regclass('public.peers') IS NOT NULL THEN
      EXECUTE 'SELECT EXISTS (SELECT 1 FROM public.peers WHERE id = $1)' INTO peer_there USING OLD.peer_id;
    END IF;
    IF to_regclass('public.groups') IS NOT NULL THEN
      EXECUTE 'SELECT EXISTS (SELECT 1 FROM public.groups WHERE id = $1)' INTO group_there USING OLD.group_id;
    END IF;
    IF peer_there AND group_there THEN
      INSERT INTO public.group_peers SELECT OLD.* ON CONFLICT DO NOTHING;
    END IF;
    RETURN NULL;
  END $f$;
  DROP TRIGGER IF EXISTS goat_guard_hold_keep ON public.group_peers;
  CREATE CONSTRAINT TRIGGER goat_guard_hold_keep AFTER DELETE OR UPDATE ON public.group_peers
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION goat_guard_hold_keep();
  ALTER TABLE public.group_peers ENABLE ALWAYS TRIGGER goat_guard_hold_keep;
END $$;

-- An earlier copy of this file exempted an account's only owner from caps.
DROP FUNCTION IF EXISTS goat_netbird_sole_owner(text, text, text);

-- Existing revoked rows predate capture triggers. Each baseline event's id is
-- goat_revocation_baseline_id(kind, subject), so the same historical fact
-- backfilled at two sites is one event, cancelled by a reinstatement at
-- either. `at = -infinity` is informational only. Never reinterpret a subject
-- with existing history during a reinstall.
INSERT INTO public.goat_revocations (id, kind, subject_id, action, at, actor, site)
SELECT goat_revocation_baseline_id('netbird.setup_key', k.id), 'netbird.setup_key', k.id, 'revoke',
       '-infinity'::timestamptz, 'guard-backfill', NULL
  FROM public.setup_keys k
 WHERE k.revoked AND NOT EXISTS (
   SELECT 1 FROM public.goat_revocations r
    WHERE r.kind = 'netbird.setup_key' AND r.subject_id = k.id);

INSERT INTO public.goat_revocations (id, kind, subject_id, action, at, actor, site)
SELECT goat_revocation_baseline_id('netbird.user', u.id), 'netbird.user', u.id, 'revoke',
       '-infinity'::timestamptz, 'guard-backfill', NULL
  FROM public.users u
 WHERE u.blocked AND NOT EXISTS (
   SELECT 1 FROM public.goat_revocations r
    WHERE r.kind = 'netbird.user' AND r.subject_id = u.id);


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
