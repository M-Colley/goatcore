-- Schema version 7: the data fixes a portal makes at start run only at the
-- hub, and write a row only when its value is empty or wrong (design
-- docs/design/island-mode-multi-writer.md §5.2).
--
-- Each was a whole-row UPDATE that every portal made at every start, before it
-- had recorded its site. Replicated, a restart at any site therefore carried
-- that site's copy of the whole row and could undo a change the hub had made
-- (the ADR 1075 label fill, P37, and the machine-grant custodian
-- normalization). The portal now calls these after it has recorded its site
-- and checked its hub (Registry.RunStartFills); away from the hub they write
-- nothing.

-- Whether this portal is at the hub: always for a portal at one site (no site
-- name); otherwise only when its site is the server's goat.hub_site and every
-- site records that hub (portal_hub(), version 5, is NULL while they differ).
-- With the setting unset a portal with a site is not the hub.
CREATE FUNCTION portal_at_hub() RETURNS boolean
LANGUAGE sql STABLE AS $$
  SELECT portal_site() = ''
      OR (portal_site() IS NOT DISTINCT FROM portal_hub_site() AND portal_hub() IS NOT DISTINCT FROM portal_site())
$$;

-- ADR 1075: a producer flagged synthetic (the pre-labels self-declaration) is
-- fidelity:notional. Only an unlabelled fidelity lane is filled.
CREATE FUNCTION portal_start_fill_labels() RETURNS integer
LANGUAGE plpgsql AS $$
DECLARE
  n integer := 0;
BEGIN
  IF NOT portal_at_hub() THEN
    RETURN 0;
  END IF;
  UPDATE vendors SET label_fidelity = 'notional' WHERE synthetic = 1 AND label_fidelity = '';
  GET DIAGNOSTICS n = ROW_COUNT;
  RETURN n;
END $$;

-- The identity fragility audit §1.2: machine_grants.custodian, and the
-- slots.enrolled_by stamps the quota join counts, once took a person's handle
-- as well as their anchor. A handle with a live slot is rewritten to that
-- slot's anchor. A grant whose anchor form already exists is left for the
-- operator (skipped): merging two grants would pick a quota nobody chose. A
-- handle on more than one live slot takes the first slot by id.
CREATE FUNCTION portal_start_normalize_custodians(OUT grants integer, OUT stamps integer, OUT skipped integer)
LANGUAGE plpgsql AS $$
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
  UPDATE slots s SET enrolled_by = a.anchor
    FROM portal_custodian_anchor a
   WHERE s.enrolled_by = a.alias;
  GET DIAGNOSTICS stamps = ROW_COUNT;
END $$;
