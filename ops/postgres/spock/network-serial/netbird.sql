-- Counters on shared rows, NetBird management database (inventory rule X15,
-- island-mode-write-inventory.md §8; row N19).
--
-- accounts.network_serial is bumped by every enrolment and every group,
-- policy, nameserver and peer change; setup_keys.used_times by every
-- enrolment. Two sites cut off from each other both increment from the same
-- value, and last-writer-wins keeps one row: the serial can go below what a
-- site's peers already hold (the client ignores a network map whose serial
-- is lower), and a one-off key can enrol a peer at each site.
--
--   a. FLOOR    - goat_network_serial_floor, BEFORE UPDATE on accounts and
--                 enabled ALWAYS (it fires inside Spock's apply too), keeps
--                 network_serial from going down at this site.
--   b. SERVED   - goat_network_serial_served(site, account_id, serial) holds,
--                 per site, the highest serial that site's management wrote.
--                 Each site writes only its own row, from an origin-only
--                 trigger on its own updates of accounts, so the rows never
--                 conflict. In the netbird_mgmt set.
--   c. RAISE    - when another site's served row lands, a trigger enabled
--                 ALWAYS raises this site's network_serial to the highest any
--                 site served. Another site's row arrives only through Spock's
--                 apply, under the replica role, and the raise is part of that
--                 apply: it carries the other site's origin and is not sent on.
--                 Last-writer-wins can drop an incoming accounts update older
--                 than the local row without firing (a); the served rows
--                 replicate either way, so every site ends on the same value.
--   d. USAGE    - goat_setup_key_used(site, setup_key_id, uses) counts the
--                 enrolments each site made from each key, from an origin-only
--                 trigger on used_times. In the netbird_mgmt set, one row per
--                 site and key, never conflicting. value_collisions lists a key
--                 whose uses at every site together are above its usage_limit,
--                 for the resolution queue, as value_collisions does for the
--                 console and portal stores.
--   e. PROVENANCE - goat_peer_provenance(peer_id, account_id, created_site,
--                 created_at) records the site where each mesh peer
--                 enrolled, which NetBird's peers row does not
--                 (phoenix-provenance.md §3). An origin-only AFTER INSERT
--                 trigger on peers writes it at the enrolling site; Spock's
--                 apply does not fire it, so no other site writes the row.
--                 It is created disabled and enabled by spock-mesh-peering
--                 once every peer site has the table.
--                 Keyed by the peer's own id, so rows never conflict. In the
--                 netbird_mgmt set. A row is never updated (a trigger enabled
--                 ALWAYS refuses it); a deleted peer's row stays.
--
--   f. LOGIN    - users.last_login never goes down at a site (a trigger
--                 enabled ALWAYS), and goat_user_login_seen(site, user_id,
--                 last_login) holds, per site, the latest login that site's
--                 management saved, from an origin-only trigger. When another
--                 site's row lands, a trigger enabled ALWAYS raises this
--                 site's users.last_login to it. A login saved while another
--                 site rewrote the same row (a role change, a block) survives
--                 the heal whichever commit Spock keeps for the row, so it
--                 does not depend on the sites' clocks (inventory row N6).
--                 Created disabled, like PROVENANCE, until every peer has
--                 the table.
--
-- A site is its Spock node name. Before this database has a Spock node no
-- served or usage row is written: nothing replicates yet.
--
-- Requires the accounts, setup_keys, peers and users tables (NetBird's AutoMigrate).
-- Idempotent: safe to re-run.

BEGIN;

CREATE TABLE IF NOT EXISTS public.goat_network_serial_served (
    site        text   NOT NULL,
    account_id  text   NOT NULL,
    serial      bigint NOT NULL,
    PRIMARY KEY (site, account_id)
);

CREATE TABLE IF NOT EXISTS public.goat_user_login_seen (
    site        text        NOT NULL,
    user_id     text        NOT NULL,
    last_login  timestamptz NOT NULL,
    PRIMARY KEY (site, user_id)
);

CREATE TABLE IF NOT EXISTS public.goat_setup_key_used (
    site          text    NOT NULL,
    setup_key_id  text    NOT NULL,
    uses          integer NOT NULL,
    PRIMARY KEY (site, setup_key_id)
);

-- This site's Spock node name, or NULL before the database has a node.
CREATE OR REPLACE FUNCTION goat_local_site() RETURNS text
LANGUAGE sql STABLE AS $$
  SELECT n.node_name::text
    FROM spock.local_node l JOIN spock.node n ON n.node_id = l.node_id;
$$;

-- (a) network_serial never goes down at this site.
CREATE OR REPLACE FUNCTION goat_network_serial_floor() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.network_serial < OLD.network_serial THEN
    NEW.network_serial := OLD.network_serial;
  END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS goat_network_serial_floor ON public.accounts;
CREATE TRIGGER goat_network_serial_floor BEFORE UPDATE ON public.accounts
  FOR EACH ROW EXECUTE FUNCTION goat_network_serial_floor();
ALTER TABLE public.accounts ENABLE ALWAYS TRIGGER goat_network_serial_floor;

-- (b) This site's management raised the serial: record what it serves.
-- Origin-only (the default enable): Spock's apply does not fire it.
CREATE OR REPLACE FUNCTION goat_network_serial_record() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
  me text := goat_local_site();
BEGIN
  IF me IS NOT NULL AND NEW.network_serial > OLD.network_serial THEN
    INSERT INTO public.goat_network_serial_served (site, account_id, serial)
    VALUES (me, NEW.id, NEW.network_serial)
    ON CONFLICT (site, account_id) DO UPDATE
      SET serial = EXCLUDED.serial
      WHERE goat_network_serial_served.serial < EXCLUDED.serial;
  END IF;
  RETURN NULL;
END $$;
DROP TRIGGER IF EXISTS goat_network_serial_record ON public.accounts;
CREATE TRIGGER goat_network_serial_record AFTER UPDATE ON public.accounts
  FOR EACH ROW EXECUTE FUNCTION goat_network_serial_record();

-- (c) Another site's served row landed: raise this site's serial to the
-- highest any site served.
CREATE OR REPLACE FUNCTION goat_network_serial_raise() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.site IS DISTINCT FROM goat_local_site() THEN
    UPDATE public.accounts a
       SET network_serial = s.top
      FROM (SELECT max(serial) AS top FROM public.goat_network_serial_served
             WHERE account_id = NEW.account_id) s
     WHERE a.id = NEW.account_id AND a.network_serial < s.top;
  END IF;
  RETURN NULL;
END $$;
DROP TRIGGER IF EXISTS goat_network_serial_raise ON public.goat_network_serial_served;
CREATE TRIGGER goat_network_serial_raise AFTER INSERT OR UPDATE ON public.goat_network_serial_served
  FOR EACH ROW EXECUTE FUNCTION goat_network_serial_raise();
ALTER TABLE public.goat_network_serial_served ENABLE ALWAYS TRIGGER goat_network_serial_raise;

-- (d) This site enrolled from a key: count it. Origin-only.
CREATE OR REPLACE FUNCTION goat_setup_key_used_record() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
  me text := goat_local_site();
BEGIN
  IF me IS NOT NULL AND NEW.used_times > OLD.used_times THEN
    INSERT INTO public.goat_setup_key_used (site, setup_key_id, uses)
    VALUES (me, NEW.id, NEW.used_times - OLD.used_times)
    ON CONFLICT (site, setup_key_id) DO UPDATE
      SET uses = goat_setup_key_used.uses + EXCLUDED.uses;
  END IF;
  RETURN NULL;
END $$;
DROP TRIGGER IF EXISTS goat_setup_key_used_record ON public.setup_keys;
CREATE TRIGGER goat_setup_key_used_record AFTER UPDATE ON public.setup_keys
  FOR EACH ROW EXECUTE FUNCTION goat_setup_key_used_record();

-- (e) The site where each mesh peer enrolled. Origin-only: Spock's apply
-- does not fire it. Nothing is written before this database has a node.
CREATE TABLE IF NOT EXISTS public.goat_peer_provenance (
    peer_id      text        PRIMARY KEY,
    account_id   text        NOT NULL,
    created_site text        NOT NULL,
    created_at   timestamptz NOT NULL DEFAULT now()
);

CREATE OR REPLACE FUNCTION goat_peer_provenance_record() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
  me text := goat_local_site();
BEGIN
  IF me IS NOT NULL THEN
    INSERT INTO public.goat_peer_provenance (peer_id, account_id, created_site)
    VALUES (NEW.id, NEW.account_id, me)
    ON CONFLICT (peer_id) DO NOTHING;
  END IF;
  RETURN NULL;
END $$;
-- Created disabled, once: a row written here replicates, and a site applying a
-- row for a table it lacks stops its subscription. spock-mesh-peering's
-- peer-provenance-backfill.yml enables it (origin-only) once every peer's
-- netbird database has the table, then places the peers enrolled meanwhile.
-- A re-run of this file keeps the trigger as it is.
DO $do$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_trigger
                  WHERE tgname = 'goat_peer_provenance_record'
                    AND tgrelid = 'public.peers'::regclass) THEN
    CREATE TRIGGER goat_peer_provenance_record AFTER INSERT ON public.peers
      FOR EACH ROW EXECUTE FUNCTION goat_peer_provenance_record();
    ALTER TABLE public.peers DISABLE TRIGGER goat_peer_provenance_record;
  END IF;
END $do$;

CREATE OR REPLACE FUNCTION goat_peer_provenance_immutable() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'goat_peer_provenance is never updated: a peer keeps the site it enrolled at (peer %)', OLD.peer_id;
END $$;
DROP TRIGGER IF EXISTS goat_peer_provenance_immutable ON public.goat_peer_provenance;
CREATE TRIGGER goat_peer_provenance_immutable BEFORE UPDATE ON public.goat_peer_provenance
  FOR EACH ROW EXECUTE FUNCTION goat_peer_provenance_immutable();
ALTER TABLE public.goat_peer_provenance ENABLE ALWAYS TRIGGER goat_peer_provenance_immutable;

-- (f) A login is kept whichever commit Spock keeps for the users row.
-- Floor: a write of the row (a replicated one too) never lowers last_login.
CREATE OR REPLACE FUNCTION goat_user_last_login_floor() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF OLD.last_login IS NOT NULL
     AND (NEW.last_login IS NULL OR NEW.last_login < OLD.last_login) THEN
    NEW.last_login := OLD.last_login;
  END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS goat_user_last_login_floor ON public.users;
CREATE TRIGGER goat_user_last_login_floor BEFORE UPDATE ON public.users
  FOR EACH ROW EXECUTE FUNCTION goat_user_last_login_floor();
ALTER TABLE public.users ENABLE ALWAYS TRIGGER goat_user_last_login_floor;

-- Record: this site's management saved a later login. Origin-only.
CREATE OR REPLACE FUNCTION goat_user_login_seen_record() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
  me text := goat_local_site();
BEGIN
  IF me IS NOT NULL AND NEW.last_login IS NOT NULL
     AND NEW.last_login IS DISTINCT FROM OLD.last_login THEN
    INSERT INTO public.goat_user_login_seen (site, user_id, last_login)
    VALUES (me, NEW.id, NEW.last_login)
    ON CONFLICT (site, user_id) DO UPDATE
      SET last_login = EXCLUDED.last_login
      WHERE goat_user_login_seen.last_login < EXCLUDED.last_login;
  END IF;
  RETURN NULL;
END $$;
-- Created disabled, once, like goat_peer_provenance_record: its rows
-- replicate. spock-mesh-peering's peer-provenance-backfill.yml enables it
-- (origin-only) once every peer's netbird database has the table.
DO $do$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_trigger
                  WHERE tgname = 'goat_user_login_seen_record'
                    AND tgrelid = 'public.users'::regclass) THEN
    CREATE TRIGGER goat_user_login_seen_record AFTER UPDATE ON public.users
      FOR EACH ROW EXECUTE FUNCTION goat_user_login_seen_record();
    ALTER TABLE public.users DISABLE TRIGGER goat_user_login_seen_record;
  END IF;
END $do$;

-- Raise: another site's row landed; this site's users.last_login becomes the
-- latest any site saved. Spock's apply carries the other site's origin, so
-- the raise is not sent on.
CREATE OR REPLACE FUNCTION goat_user_login_seen_raise() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.site IS DISTINCT FROM goat_local_site() THEN
    UPDATE public.users u
       SET last_login = NEW.last_login
     WHERE u.id = NEW.user_id
       AND (u.last_login IS NULL OR u.last_login < NEW.last_login);
  END IF;
  RETURN NULL;
END $$;
DROP TRIGGER IF EXISTS goat_user_login_seen_raise ON public.goat_user_login_seen;
CREATE TRIGGER goat_user_login_seen_raise AFTER INSERT OR UPDATE ON public.goat_user_login_seen
  FOR EACH ROW EXECUTE FUNCTION goat_user_login_seen_raise();
ALTER TABLE public.goat_user_login_seen ENABLE ALWAYS TRIGGER goat_user_login_seen_raise;

-- The resolution queue's input for the NetBird store, in the shape of the
-- console's and the portal's: a key with a usage limit whose enrolments at
-- every site together exceed it. The peers stay; the operator decides.
CREATE OR REPLACE VIEW value_collisions AS
  SELECT 'invariant'::text AS kind, 'setup_keys'::text AS table_name, k.id::text AS value,
         format('%s enrolments from a key with usage_limit %s (%s)', sum(u.uses), k.usage_limit,
                string_agg(u.site || ' ' || u.uses, ', ' ORDER BY u.site)) AS detail,
         ''::text AS remote_origin, NULL::timestamptz AS logged_at
    FROM public.setup_keys k JOIN public.goat_setup_key_used u ON u.setup_key_id = k.id
   WHERE k.usage_limit > 0
   GROUP BY k.id, k.usage_limit
  HAVING sum(u.uses) > k.usage_limit;

COMMIT;
