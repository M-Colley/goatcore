-- Schema version 11: the hub and the hub epoch are read only from the record
-- the installer keeps at this site (design island-mode-multi-writer.md §5.2).
--
-- The goat-zenoh-portal-store role installs ops/goat-zenoh-portal/installer/hub.sql
-- into this database as the database's postgres role and writes its one row from
-- goatnet_hub_site and goatnet_hub_epoch. That record is in its own schema,
-- goat_installer, which the installer owns: no other role reads or writes the
-- table, and only the portal's login calls its two readers. The functions
-- below read only those readers, and only when the installer made them. No
-- setting of a session, a role or the database changes them. Where the installer has not run, no hub is named: a portal
-- with a site then does not start (Registry.RequireHub), and every hub-only
-- write is refused.
--
-- Every site reaches this version before the registry joins a replication set
-- (spock_mesh_schema_floor).

-- True when the reader named exists, runs as its owner, and both it and its
-- schema belong to the installer: the database's bootstrap role, oid 10. This
-- assumes the bootstrap role is the role goat-zenoh-portal-store connects as
-- (postgres, the role initdb made in its container). installer/hub.sql stops
-- when any other role runs it, so a different installer fails the deploy
-- rather than leaving a record read as no hub; the store role's owner check
-- then compares every object in goat_installer to current_user. A reader any
-- other role made is not read.
CREATE FUNCTION portal_hub_reader_is_installed(p_reader text) RETURNS boolean
LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
  SELECT EXISTS (
    SELECT 1 FROM pg_proc p
      JOIN pg_namespace n ON n.oid = p.pronamespace
     WHERE p.oid = to_regprocedure(p_reader) AND p.prosecdef
       AND p.proowner = 10::oid AND n.nspowner = 10::oid)
$$;

CREATE OR REPLACE FUNCTION portal_hub_site() RETURNS text
LANGUAGE plpgsql STABLE SET search_path = pg_catalog, public AS $$
BEGIN
  IF NOT portal_hub_reader_is_installed('goat_installer.hub_site()') THEN
    RETURN NULL;
  END IF;
  RETURN nullif(goat_installer.hub_site(), '');
END $$;

-- The epoch counts only when it is at least 128 bits of hex (a uuid, or
-- `openssl rand -hex 16` or longer; dashes allowed); anything shorter is unset.
CREATE OR REPLACE FUNCTION portal_hub_epoch() RETURNS text
LANGUAGE plpgsql STABLE SET search_path = pg_catalog, public AS $$
DECLARE e text;
BEGIN
  IF NOT portal_hub_reader_is_installed('goat_installer.hub_epoch()') THEN
    RETURN NULL;
  END IF;
  e := nullif(goat_installer.hub_epoch(), '');
  IF length(replace(e, '-', '')) >= 32 AND replace(e, '-', '') ~ '^[0-9a-fA-F]+$' THEN
    RETURN e;
  END IF;
  RETURN NULL;
END $$;

-- The hub-only refusals name the installer's record, not a setting. Each
-- function below is its earlier version unchanged except for that text.

CREATE OR REPLACE FUNCTION portal_slot_ranges_hub_only() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  -- A portal at one site only (no site name) keeps writing its own ranges.
  IF portal_site() <> '' AND portal_site() IS DISTINCT FROM portal_hub_site() THEN
    RAISE EXCEPTION USING ERRCODE = 'GP001',
      MESSAGE = format('slot ranges are written only at the hub (%s); this portal is at %s',
                       coalesce(portal_hub_site(), 'no hub recorded'), portal_site()),
      HINT = 'set PORTAL_SLOT_RANGES at the hub; every other site declares the same list and reads the rows the hub wrote';
  END IF;
  RETURN coalesce(NEW, OLD);
END $$;

CREATE OR REPLACE FUNCTION portal_remove_govern_admin(p_id text, p_by text) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
  v_org text;
  v_status text;
  v_active integer;
BEGIN
  IF NOT portal_at_hub() THEN
    RAISE EXCEPTION USING ERRCODE = 'GP001',
      MESSAGE = format('govern admins are removed only at the hub (%s); this portal is at %s',
                       coalesce(portal_hub_site(), 'no hub recorded'), portal_site()),
      HINT = 'remove the nomination at the hub';
  END IF;
  SELECT org, status INTO v_org, v_status FROM govern_admins WHERE id = p_id FOR UPDATE;
  IF NOT FOUND THEN
    RAISE EXCEPTION USING ERRCODE = 'P0002', MESSAGE = format('govern admin %s not found', p_id);
  END IF;
  IF v_status <> 'active' THEN
    RETURN;
  END IF;
  -- Lock the org's active rows so two removals at the hub cannot both pass.
  PERFORM 1 FROM govern_admins WHERE org = v_org AND status = 'active' FOR UPDATE;
  SELECT count(*) INTO v_active FROM govern_admins WHERE org = v_org AND status = 'active';
  IF v_active <= 1 THEN
    RAISE EXCEPTION USING ERRCODE = 'GP003',
      MESSAGE = format('%s is the last active govern admin of %s', p_id, v_org);
  END IF;
  UPDATE govern_admins SET status = 'removed', removed_at = extract(epoch FROM now())::bigint, removed_by = p_by
   WHERE id = p_id AND status = 'active';
END $$;

CREATE OR REPLACE FUNCTION portal_restamp_slot_at(p_slot text, p_by text, p_class text, p_autonomy text,
                                       p_affiliation text, p_workloads text, p_actor text, p_at bigint)
RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
  v_assignment text;
BEGIN
  IF NOT portal_at_hub() THEN
    RAISE EXCEPTION USING ERRCODE = 'GP001',
      MESSAGE = format('a slot''s custody is re-stamped only at the hub (%s); this portal is at %s',
                       coalesce(portal_hub_site(), 'no hub recorded'), portal_site()),
      HINT = 're-stamp at the hub, while every site records the same hub';
  END IF;
  IF portal_site() <> '' AND portal_hub_epoch() IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'GP001',
      MESSAGE = 'a re-stamp needs the hub epoch, and this site has none recorded of at least 128 bits of hex',
      HINT = 'set goatnet_hub_epoch (128 bits of random hex) and run the goat-zenoh-portal-store role, which records it in this database';
  END IF;
  SELECT assignment_id INTO v_assignment FROM slots
   WHERE slot_id = p_slot AND assigned_to IS NOT NULL AND revoked_at IS NULL;
  IF NOT FOUND THEN
    RAISE EXCEPTION USING ERRCODE = 'P0002', MESSAGE = format('slot %s is not assigned', p_slot);
  END IF;
  INSERT INTO portal_slot_restamps (slot_id, assignment_id, enrolled_by, node_class, autonomy, affiliation,
                                    workloads, made_by, made_site, epoch)
  VALUES (p_slot, v_assignment, p_by, p_class, p_autonomy, p_affiliation, p_workloads, p_actor,
          portal_site(), portal_hub_epoch());
  PERFORM portal_slot_enrolment_put(p_slot, p_by, p_class, p_autonomy, p_affiliation, p_workloads, p_at);
END $$;

CREATE OR REPLACE FUNCTION portal_restamp_affiliation(p_slot text, p_from text, p_to text, p_actor text)
RETURNS integer
LANGUAGE plpgsql AS $$
DECLARE
  s record;
  n integer;
BEGIN
  SELECT enrolled_by, node_class, autonomy, affiliation, workloads, enrolled_at,
         (assigned_to IS NOT NULL AND revoked_at IS NULL) AS live
    INTO s FROM slots WHERE slot_id = p_slot;
  IF NOT FOUND OR s.affiliation IS DISTINCT FROM p_from THEN
    RETURN 0;
  END IF;
  IF s.live THEN
    PERFORM portal_restamp_slot_at(p_slot, s.enrolled_by, s.node_class, s.autonomy, p_to, s.workloads, p_actor,
                                   s.enrolled_at);
    RETURN 1;
  END IF;
  IF NOT portal_at_hub() THEN
    RAISE EXCEPTION USING ERRCODE = 'GP001',
      MESSAGE = format('a slot''s affiliation is repaired only at the hub (%s); this portal is at %s',
                       coalesce(portal_hub_site(), 'no hub recorded'), portal_site());
  END IF;
  PERFORM set_config('portal.enrolment_write', 'on', true);
  UPDATE slots SET affiliation = p_to WHERE slot_id = p_slot AND affiliation = p_from;
  GET DIAGNOSTICS n = ROW_COUNT;
  PERFORM set_config('portal.enrolment_write', 'off', true);
  RETURN n;
END $$;
