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
--
-- A site is its Spock node name. Before this database has a Spock node no
-- served or usage row is written: nothing replicates yet.
--
-- Requires the accounts and setup_keys tables (NetBird's AutoMigrate).
-- Idempotent: safe to re-run.

BEGIN;

CREATE TABLE IF NOT EXISTS public.goat_network_serial_served (
    site        text   NOT NULL,
    account_id  text   NOT NULL,
    serial      bigint NOT NULL,
    PRIMARY KEY (site, account_id)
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
