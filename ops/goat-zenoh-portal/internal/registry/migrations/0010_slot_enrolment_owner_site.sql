-- Schema version 10: a slot's enrolment record is an owner-site column class,
-- the local half (design docs/design/island-mode-multi-writer.md §5.2).
--
-- The record is enrolled_by, node_class, autonomy, affiliation, workloads and
-- enrolled_at, written in one UPDATE and guarded as one unit, so it is never
-- half one site's and half another's. Built here:
--   REFUSE      at a portal with a site, only the functions below change the
--               record; any other local write of it is refused (GP001). A new
--               assignment (a new assignment_id, which allocateSlot makes)
--               starts a new record. A portal with no site has one writer and
--               is not checked.
--   ENROL       portal_enrol_slot, only at the site that owns the slot.
--   RE-STAMP    the operator's custody re-stamp, the affiliation repair of a
--               live slot and the hub's start rekey of custody stamps run only
--               at the hub, and are captured as insert-only rows of
--               portal_slot_restamps, with the assignment and the hub epoch.
--   PRECEDENCE  within one assignment a re-stamp overrides the owner's
--               enrolment, and the owner's later enrolment of that assignment
--               is refused (GP004) until the slot is assigned again.
--   CUSTODY END portal_end_custody clears the custody of every machine an
--               anchor enrolled when that anchor's holder ends (revoke,
--               allocation, hand-over, reissue). It only removes authority,
--               and the anchor's own slot may be owned by another site than
--               its machines, so it runs at any site.
-- Not built here: the guard at Spock's apply (a tuple from a site that does
-- not own the slot keeps the local record) and the arrival of re-stamps; they
-- need the sending node inside Spock's apply.

CREATE TABLE portal_slot_restamps (
    id            TEXT COLLATE "C" PRIMARY KEY DEFAULT gen_random_uuid()::text,
    slot_id       TEXT COLLATE "C" NOT NULL,
    assignment_id TEXT COLLATE "C",
    enrolled_by   TEXT COLLATE "C",
    node_class    TEXT COLLATE "C",
    autonomy      TEXT COLLATE "C",
    affiliation   TEXT COLLATE "C",
    workloads     TEXT COLLATE "C",
    made_at       BIGINT NOT NULL DEFAULT extract(epoch FROM clock_timestamp())::bigint,
    made_by       TEXT COLLATE "C" NOT NULL DEFAULT '',
    made_site     TEXT COLLATE "C" NOT NULL DEFAULT '',
    epoch         TEXT COLLATE "C"
);
CREATE INDEX portal_slot_restamps_slot_idx ON portal_slot_restamps (slot_id, assignment_id);
CREATE TRIGGER portal_slot_restamps_insert_only BEFORE UPDATE ON portal_slot_restamps
  FOR EACH ROW EXECUTE FUNCTION portal_insert_only();
ALTER TABLE portal_slot_restamps ENABLE ALWAYS TRIGGER portal_slot_restamps_insert_only;

-- REFUSE: a local change of the record outside the functions below.
CREATE FUNCTION portal_slot_enrolment_refuse() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF portal_site() = '' THEN
    RETURN NEW;  -- a portal at one site only: one writer, as before
  END IF;
  IF NEW.assignment_id IS DISTINCT FROM OLD.assignment_id THEN
    RETURN NEW;  -- a new assignment starts a new record
  END IF;
  IF (NEW.enrolled_by, NEW.node_class, NEW.autonomy, NEW.affiliation, NEW.workloads, NEW.enrolled_at)
     IS NOT DISTINCT FROM
     (OLD.enrolled_by, OLD.node_class, OLD.autonomy, OLD.affiliation, OLD.workloads, OLD.enrolled_at) THEN
    RETURN NEW;
  END IF;
  IF current_setting('portal.enrolment_write', true) IS DISTINCT FROM 'on' THEN
    RAISE EXCEPTION USING ERRCODE = 'GP001',
      MESSAGE = format('slot %s: its enrolment record is written only by an enrolment at the site that owns it, or a re-stamp at the hub',
                       OLD.slot_id);
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER slots_enrolment_refuse BEFORE UPDATE ON slots
  FOR EACH ROW EXECUTE FUNCTION portal_slot_enrolment_refuse();

-- Write the record of an assigned, unrevoked slot; returns the rows changed.
CREATE FUNCTION portal_slot_enrolment_put(p_slot text, p_by text, p_class text, p_autonomy text,
                                          p_affiliation text, p_workloads text, p_at bigint)
RETURNS integer
LANGUAGE plpgsql AS $$
DECLARE
  n integer;
BEGIN
  PERFORM set_config('portal.enrolment_write', 'on', true);
  UPDATE slots SET enrolled_by = p_by, node_class = p_class, autonomy = p_autonomy,
                   affiliation = p_affiliation, workloads = p_workloads, enrolled_at = p_at
   WHERE slot_id = p_slot AND assigned_to IS NOT NULL AND revoked_at IS NULL;
  GET DIAGNOSTICS n = ROW_COUNT;
  PERFORM set_config('portal.enrolment_write', 'off', true);
  RETURN n;
END $$;

-- ENROL: only at the site that owns the slot (GP001; a slot outside every
-- range, or held by two, is the hub's, as version 5 decides), on an assigned,
-- unrevoked slot (P0002), and not inside an assignment the hub has re-stamped
-- (GP004).
CREATE FUNCTION portal_enrol_slot(p_slot text, p_by text, p_class text, p_autonomy text,
                                  p_affiliation text, p_workloads text)
RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
  v_assignment text;
BEGIN
  PERFORM portal_require_slot_owner(p_slot);
  SELECT assignment_id INTO v_assignment FROM slots
   WHERE slot_id = p_slot AND assigned_to IS NOT NULL AND revoked_at IS NULL;
  IF NOT FOUND THEN
    RAISE EXCEPTION USING ERRCODE = 'P0002', MESSAGE = format('slot %s is not assigned', p_slot);
  END IF;
  IF EXISTS (SELECT 1 FROM portal_slot_restamps
              WHERE slot_id = p_slot AND assignment_id IS NOT DISTINCT FROM v_assignment) THEN
    RAISE EXCEPTION USING ERRCODE = 'GP004',
      MESSAGE = format('slot %s: the hub re-stamped this assignment''s enrolment record', p_slot),
      HINT = 'a new enrolment of the slot needs a new assignment of it';
  END IF;
  PERFORM portal_slot_enrolment_put(p_slot, p_by, p_class, p_autonomy, p_affiliation, p_workloads,
                                    extract(epoch FROM now())::bigint);
END $$;

-- RE-STAMP: only at the hub (portal_at_hub, version 7: its site is
-- goat.hub_site and every site records that hub), with the hub epoch at a
-- portal that has a site (GP001 while goat.hub_epoch is unset), on an
-- assigned, unrevoked slot (P0002). Captured, then written.
CREATE FUNCTION portal_restamp_slot_at(p_slot text, p_by text, p_class text, p_autonomy text,
                                       p_affiliation text, p_workloads text, p_actor text, p_at bigint)
RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
  v_assignment text;
BEGIN
  IF NOT portal_at_hub() THEN
    RAISE EXCEPTION USING ERRCODE = 'GP001',
      MESSAGE = format('a slot''s custody is re-stamped only at the hub (%s); this portal is at %s',
                       coalesce(portal_hub_site(), 'goat.hub_site unset'), portal_site()),
      HINT = 're-stamp at the hub, while every site records the same hub';
  END IF;
  IF portal_site() <> '' AND portal_hub_epoch() IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'GP001',
      MESSAGE = 'a re-stamp needs the hub epoch, and goat.hub_epoch is unset or shorter than 128 bits of hex',
      HINT = 'write goatnet_hub_epoch (128 bits of random hex) as goat.hub_epoch on this server';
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

-- The operator's custody re-stamp: the record is stamped now, as an enrolment is.
CREATE FUNCTION portal_restamp_slot(p_slot text, p_by text, p_class text, p_autonomy text,
                                    p_affiliation text, p_workloads text, p_actor text)
RETURNS void
LANGUAGE sql AS $$
  SELECT portal_restamp_slot_at(p_slot, p_by, p_class, p_autonomy, p_affiliation, p_workloads, p_actor,
                                extract(epoch FROM now())::bigint)
$$;

-- CUSTODY END: the custody of every machine p_anchor enrolled ends with that
-- anchor's holder (GHSA-fghv); with p_before, only stamps made before it (a
-- reissue keeps what the current holder enrolled since its assignment).
-- Returns the slots changed.
CREATE FUNCTION portal_end_custody(p_anchor text, p_before bigint DEFAULT NULL)
RETURNS integer
LANGUAGE plpgsql AS $$
DECLARE
  n integer;
BEGIN
  PERFORM set_config('portal.enrolment_write', 'on', true);
  UPDATE slots SET enrolled_by = NULL
   WHERE enrolled_by = p_anchor
     AND (p_before IS NULL OR enrolled_at IS NULL OR enrolled_at < p_before);
  GET DIAGNOSTICS n = ROW_COUNT;
  PERFORM set_config('portal.enrolment_write', 'off', true);
  RETURN n;
END $$;

-- The hub's start rekey of custody stamps (version 7) is a re-stamp of each
-- slot it changes: captured, then written. At a hub that cannot capture (no
-- epoch) it rekeys the grants only and leaves the stamps.
CREATE OR REPLACE FUNCTION portal_start_normalize_custodians(OUT grants integer, OUT stamps integer, OUT skipped integer)
LANGUAGE plpgsql AS $$
DECLARE
  s record;
BEGIN
  grants := 0; stamps := 0; skipped := 0;
  IF NOT portal_at_hub() THEN
    RETURN;
  END IF;
  CREATE TEMP TABLE IF NOT EXISTS portal_custodian_anchor (alias text PRIMARY KEY, anchor text NOT NULL) ON COMMIT DROP;
  TRUNCATE portal_custodian_anchor;
  INSERT INTO portal_custodian_anchor (alias, anchor)
    SELECT assigned_to, min(slot_id) FROM slots
     WHERE assigned_to IS NOT NULL AND revoked_at IS NULL
     GROUP BY assigned_to
    HAVING min(slot_id) <> assigned_to;
  SELECT count(*) INTO skipped
    FROM machine_grants g JOIN portal_custodian_anchor a ON g.custodian = a.alias
   WHERE EXISTS (SELECT 1 FROM machine_grants x WHERE x.custodian = a.anchor);
  UPDATE machine_grants g SET custodian = a.anchor
    FROM portal_custodian_anchor a
   WHERE g.custodian = a.alias
     AND NOT EXISTS (SELECT 1 FROM machine_grants x WHERE x.custodian = a.anchor);
  GET DIAGNOSTICS grants = ROW_COUNT;
  -- A leaf's custodian (slot_leaves.issued_for_custodian, copied from
  -- enrolled_by at mint and by version 2's backfill) can hold the same handle;
  -- the machine-quota quarantine count (machineQuarantineSQL) keys on the
  -- anchor, so a handle-keyed leaf would be left out of the quota.
  UPDATE slot_leaves l SET issued_for_custodian = a.anchor
    FROM portal_custodian_anchor a
   WHERE l.issued_for_custodian = a.alias;
  IF portal_site() <> '' AND portal_hub_epoch() IS NULL THEN
    RETURN;
  END IF;
  FOR s IN SELECT sl.slot_id, sl.assignment_id, a.anchor, sl.node_class, sl.autonomy, sl.affiliation,
                  sl.workloads, sl.enrolled_at
             FROM slots sl JOIN portal_custodian_anchor a ON sl.enrolled_by = a.alias
            WHERE sl.assigned_to IS NOT NULL AND sl.revoked_at IS NULL LOOP
    INSERT INTO portal_slot_restamps (slot_id, assignment_id, enrolled_by, node_class, autonomy, affiliation,
                                      workloads, made_by, made_site, epoch)
    VALUES (s.slot_id, s.assignment_id, s.anchor, s.node_class, s.autonomy, s.affiliation, s.workloads,
            'system:normalize-custodians', portal_site(), portal_hub_epoch());
    stamps := stamps + portal_slot_enrolment_put(s.slot_id, s.anchor, s.node_class, s.autonomy, s.affiliation,
                                                 s.workloads, s.enrolled_at);
  END LOOP;
END $$;

-- The operator's affiliation repair (affiliation_repair.go) of one slot, made
-- only when the slot still carries the affiliation being repaired; returns the
-- rows changed. A live slot (assigned, unrevoked) is re-stamped: captured for
-- its assignment. A slot with no live assignment has no record to protect and
-- is written directly; at a portal with a site, only at the hub.
CREATE FUNCTION portal_restamp_affiliation(p_slot text, p_from text, p_to text, p_actor text)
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
                       coalesce(portal_hub_site(), 'goat.hub_site unset'), portal_site());
  END IF;
  PERFORM set_config('portal.enrolment_write', 'on', true);
  UPDATE slots SET affiliation = p_to WHERE slot_id = p_slot AND affiliation = p_from;
  GET DIAGNOSTICS n = ROW_COUNT;
  PERFORM set_config('portal.enrolment_write', 'off', true);
  RETURN n;
END $$;
