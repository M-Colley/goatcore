-- Schema version 6: the goatnet's hub as the database server names it, and
-- slot ranges written only at the hub (design
-- docs/design/island-mode-multi-writer.md §5.2).
--
-- The hub is the server setting goat.hub_site, the hub's Spock node name,
-- which ory-narrow-repset writes cluster-wide from goatnet_hub_site. The
-- portal's GOAT_HUB_SITE (portal_site.hub, version 5) must equal it: the
-- portal refuses to start otherwise (Registry.RequireHub). goat.hub_epoch,
-- the value the operator makes new at every hub move, is read the way the
-- hub-owned column guard reads it; nothing in this version uses it yet.
--
-- slot_ranges decides which site owns a slot, so it is written only at the
-- hub: a local write at any other site is refused (GP001). Spock's apply runs
-- as a replica and fires no ordinary trigger, so the hub's rows still arrive
-- at every site. No two ranges written here overlap: version 5's trigger
-- names the clash, and now takes a transaction lock first, so two writes made
-- at once are checked one after the other. No constraint holds it, since a
-- constraint is also checked at apply, where a refusal would drop the whole
-- remote transaction; a slot that two arriving ranges both hold is the hub's
-- (version 5, portal_slot_owner).
--
-- A site with a name claims a slot only from a range stored for it: while no
-- range is stored (before the hub declares any, or while the hub replaces the
-- list), such a site claims nothing. Version 5 let every claim through then,
-- so every running site could take any slot. A portal with no site name
-- claims any slot, as before.
--
-- Every site reaches this version before the registry joins a replication set
-- (spock-mesh-peering refuses a join below spock_mesh_schema_floor).

CREATE FUNCTION portal_hub_site() RETURNS text
LANGUAGE sql STABLE AS $$
  SELECT nullif(current_setting('goat.hub_site', true), '')
$$;

-- The epoch counts only when it is at least 128 bits of hex (a uuid, or
-- `openssl rand -hex 16` or longer; dashes allowed); anything shorter is unset.
CREATE FUNCTION portal_hub_epoch() RETURNS text
LANGUAGE sql STABLE AS $$
  SELECT CASE WHEN length(replace(e, '-', '')) >= 32 AND replace(e, '-', '') ~ '^[0-9a-fA-F]+$'
              THEN e END
    FROM (SELECT nullif(current_setting('goat.hub_epoch', true), '') AS e) s
$$;

CREATE FUNCTION portal_slot_ranges_hub_only() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  -- A portal at one site only (no site name) keeps writing its own ranges.
  IF portal_site() <> '' AND portal_site() IS DISTINCT FROM portal_hub_site() THEN
    RAISE EXCEPTION USING ERRCODE = 'GP001',
      MESSAGE = format('slot ranges are written only at the hub (%s); this portal is at %s',
                       coalesce(portal_hub_site(), 'goat.hub_site unset'), portal_site()),
      HINT = 'set PORTAL_SLOT_RANGES at the hub; every other site declares the same list and reads the rows the hub wrote';
  END IF;
  RETURN coalesce(NEW, OLD);
END $$;

CREATE TRIGGER slot_ranges_hub_only BEFORE INSERT OR UPDATE OR DELETE ON slot_ranges
  FOR EACH ROW EXECUTE FUNCTION portal_slot_ranges_hub_only();

CREATE OR REPLACE FUNCTION portal_slot_ranges_disjoint() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE o slot_ranges%ROWTYPE;
BEGIN
  -- One local range write at a time: the check below then sees every range
  -- committed before it.
  PERFORM pg_advisory_xact_lock(hashtextextended('portal-slot-ranges', 0));
  SELECT * INTO o FROM slot_ranges
   WHERE NEW.lo <= hi AND lo <= NEW.hi AND NOT (site = NEW.site AND lo = NEW.lo) LIMIT 1;
  IF FOUND THEN
    RAISE EXCEPTION USING ERRCODE = 'check_violation',
      MESSAGE = format('slot range %s:%s-%s overlaps %s:%s-%s', NEW.site, NEW.lo, NEW.hi, o.site, o.lo, o.hi);
  END IF;
  RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION portal_slot_claimable(p_idx bigint) RETURNS boolean
LANGUAGE sql STABLE AS $$
  SELECT portal_site() = '' OR portal_slot_owner(p_idx) = portal_site()
$$;
