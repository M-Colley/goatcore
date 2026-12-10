-- Schema version 12: the store refuses a write for a slot whose stored owner is
-- another site, and the grant half of a machine affiliation repair away from
-- the hub (gate row I6; design island-mode-write-inventory.md §3, inventory
-- rows P1, P13, P14, P15, P16).
--
-- The site is this site's stored row (portal_site()), whose name is not emptied
-- and whose row is not deleted or truncated once set. A slot's stored owner is
-- the site whose stored range holds it (portal_slot_owner()), or, for a slot in
-- no single range, the hub the installer records (portal_hub_site(), schema
-- version 11) while every site names that hub. Each function below runs with a
-- search_path of pg_catalog, the registry's own schema and then pg_temp, fixed
-- when this migration runs. A portal with no site name has one writer and
-- refuses none of these.
--
-- The triggers are ordinary: they fire on this site's own writes and not
-- inside Spock's apply (session_replication_role = replica), so the owner's
-- changes reach every site unchanged.

-- The site that owns the slot at p_idx, or NULL when none can be named.
CREATE FUNCTION portal_slot_owner_site(p_idx bigint) RETURNS text
LANGUAGE sql STABLE AS $$
  SELECT coalesce(nullif(portal_slot_owner(p_idx), ''),
                  CASE WHEN portal_hub_site() IS NOT DISTINCT FROM portal_hub() THEN portal_hub_site() END)
$$;

-- Refuse (GP001) unless this site is the slot's stored owner.
CREATE FUNCTION portal_require_slot_owner_site(p_idx bigint, p_slot text, p_what text) RETURNS void
LANGUAGE plpgsql STABLE AS $$
DECLARE v_owner text := portal_slot_owner_site(p_idx);
BEGIN
  IF v_owner IS DISTINCT FROM portal_site() THEN
    RAISE EXCEPTION USING ERRCODE = 'GP001',
      MESSAGE = format('%s of slot %s is made only at the site that owns the slot (%s), and this is site %s',
                       p_what, p_slot, coalesce(v_owner, 'none named'), portal_site()),
      HINT    = format('make this change at site %s; while that site is cut off, it waits until the link returns',
                       coalesce(v_owner, 'that owns the slot'));
  END IF;
END $$;

-- REFUSE for a slot whose stored owner is another site:
--   UPDATE: a claim (the slot gets a holder: assigned_to set or changed,
--           revoked_at cleared, or a new assignment_id) of a slot outside this
--           site's range; a change of assignment_id, identity_id or
--           lifecycle_class; and, at any site, a change of idx or slot_id;
--   INSERT: a row at an index another slot holds, and a row that carries a
--           holder, an assignment, an identity or a lifecycle class (an
--           unassigned row at a new index, as the slot pool writes, is taken);
--   DELETE: any row.
CREATE FUNCTION portal_slot_owner_refuse() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF portal_site() = '' THEN
    RETURN coalesce(NEW, OLD);
  END IF;
  IF TG_OP = 'DELETE' THEN
    PERFORM portal_require_slot_owner_site(OLD.idx, OLD.slot_id, 'the removal');
    RETURN OLD;
  END IF;
  IF TG_OP = 'INSERT' THEN
    -- Inserts take one lock, so at READ COMMITTED (the default) two inserts at
    -- one new index are decided one after the other.
    PERFORM pg_advisory_xact_lock(hashtextextended('portal-slot-index', 0));
    IF EXISTS (SELECT 1 FROM slots WHERE idx = NEW.idx AND slot_id <> NEW.slot_id) THEN
      RAISE EXCEPTION USING ERRCODE = 'GP001',
        MESSAGE = format('slot index %s is already held by another slot; this is site %s', NEW.idx, portal_site());
    END IF;
    IF NEW.assigned_to IS NOT NULL OR NEW.assignment_id IS NOT NULL OR NEW.identity_id IS NOT NULL
       OR NEW.lifecycle_class <> '' THEN
      IF NEW.assigned_to IS NOT NULL AND NOT portal_slot_claimable(NEW.idx) THEN
        RAISE EXCEPTION USING ERRCODE = 'GP001',
          MESSAGE = format('slot %s is claimed only at the site whose range holds it (%s), and this is site %s',
                           NEW.slot_id, coalesce(nullif(portal_slot_owner(NEW.idx), ''), 'no single range'), portal_site()),
          HINT    = 'claim a slot of this site''s own range';
      END IF;
      PERFORM portal_require_slot_owner_site(NEW.idx, NEW.slot_id, 'an assigned row');
    END IF;
    RETURN NEW;
  END IF;
  IF NEW.idx IS DISTINCT FROM OLD.idx OR NEW.slot_id IS DISTINCT FROM OLD.slot_id THEN
    RAISE EXCEPTION USING ERRCODE = 'GP001',
      MESSAGE = format('slot %s keeps its anchor and its index %s; this is site %s', OLD.slot_id, OLD.idx, portal_site());
  END IF;
  IF NEW.assigned_to IS NOT NULL
     AND (NEW.assigned_to IS DISTINCT FROM OLD.assigned_to OR OLD.revoked_at IS NOT NULL
          OR NEW.assignment_id IS DISTINCT FROM OLD.assignment_id)
     AND NOT portal_slot_claimable(OLD.idx) THEN
    RAISE EXCEPTION USING ERRCODE = 'GP001',
      MESSAGE = format('slot %s is claimed only at the site whose range holds it (%s), and this is site %s',
                       OLD.slot_id, coalesce(nullif(portal_slot_owner(OLD.idx), ''), 'no single range'), portal_site()),
      HINT    = 'claim a slot of this site''s own range';
  END IF;
  IF (NEW.assignment_id, NEW.identity_id, NEW.lifecycle_class)
     IS DISTINCT FROM (OLD.assignment_id, OLD.identity_id, OLD.lifecycle_class) THEN
    PERFORM portal_require_slot_owner_site(OLD.idx, OLD.slot_id, 'a change of assignment, identity or lifecycle class');
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER slots_owner_refuse BEFORE INSERT OR UPDATE OR DELETE ON slots
  FOR EACH ROW EXECUTE FUNCTION portal_slot_owner_refuse();

-- The site row's name, once set, is not emptied, and the row is not deleted
-- or truncated.
CREATE FUNCTION portal_site_name_kept() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF OLD.site <> '' AND (TG_OP = 'DELETE' OR NEW.site = '') THEN
    RAISE EXCEPTION USING ERRCODE = 'check_violation',
      MESSAGE = format('this portal''s site name, %s, is not emptied, and its row is not deleted', OLD.site);
  END IF;
  RETURN coalesce(NEW, OLD);
END $$;
CREATE TRIGGER portal_site_name_kept BEFORE UPDATE OR DELETE ON portal_site
  FOR EACH ROW EXECUTE FUNCTION portal_site_name_kept();

-- TRUNCATE skips row triggers, so each table above refuses it as a statement:
-- slots and the site row at a portal with a site name, slot ranges away from
-- the hub.
CREATE FUNCTION portal_truncate_refuse() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF portal_site() = '' THEN
    RETURN NULL;
  END IF;
  IF TG_TABLE_NAME = 'slot_ranges' AND portal_at_hub() THEN
    RETURN NULL;
  END IF;
  RAISE EXCEPTION USING ERRCODE = 'GP001',
    MESSAGE = format('%s is not truncated at site %s', TG_TABLE_NAME, portal_site());
END $$;
CREATE TRIGGER slots_truncate_refuse BEFORE TRUNCATE ON slots
  FOR EACH STATEMENT EXECUTE FUNCTION portal_truncate_refuse();
CREATE TRIGGER slot_ranges_truncate_refuse BEFORE TRUNCATE ON slot_ranges
  FOR EACH STATEMENT EXECUTE FUNCTION portal_truncate_refuse();
CREATE TRIGGER portal_site_truncate_refuse BEFORE TRUNCATE ON portal_site
  FOR EACH STATEMENT EXECUTE FUNCTION portal_truncate_refuse();

-- The enrolment guard (version 10, inventory row P15) reads the slot's owner
-- from the stored row. At a portal with a site name, a change of a slot's
-- enrolment record within one assignment is refused (GP001) unless the write
-- holds the marker the functions below take for their one write (a temporary
-- table each creates and drops, which needs the database's TEMPORARY
-- privilege), and is then taken only:
--   at any site, for an end of custody: enrolled_by cleared, the rest unchanged;
--   at the hub, for an assignment the hub has re-stamped, or for a slot with
--   no live assignment;
--   at the site that is the slot's stored owner, unless the hub has
--   re-stamped this assignment (GP004).
-- What refuses another site's write is the slot's stored owner, read here.
CREATE FUNCTION portal_enrolment_write_begin() RETURNS void
LANGUAGE plpgsql AS $$
BEGIN
  CREATE TEMPORARY TABLE IF NOT EXISTS portal_enrolment_write (held boolean) ON COMMIT DROP;
END $$;

CREATE FUNCTION portal_enrolment_write_end() RETURNS void
LANGUAGE plpgsql AS $$
BEGIN
  DROP TABLE IF EXISTS pg_temp.portal_enrolment_write;
END $$;

CREATE OR REPLACE FUNCTION portal_slot_enrolment_refuse() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF portal_site() = '' THEN
    RETURN NEW;
  END IF;
  IF NEW.assignment_id IS DISTINCT FROM OLD.assignment_id THEN
    RETURN NEW;  -- a new assignment starts a new record
  END IF;
  IF (NEW.enrolled_by, NEW.node_class, NEW.autonomy, NEW.affiliation, NEW.workloads, NEW.enrolled_at)
     IS NOT DISTINCT FROM
     (OLD.enrolled_by, OLD.node_class, OLD.autonomy, OLD.affiliation, OLD.workloads, OLD.enrolled_at) THEN
    RETURN NEW;
  END IF;
  IF to_regclass('pg_temp.portal_enrolment_write') IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'GP001',
      MESSAGE = format('slot %s: its enrolment record is written only by an enrolment at the site that owns it, or a re-stamp at the hub',
                       OLD.slot_id);
  END IF;
  IF NEW.enrolled_by IS NULL
     AND (NEW.node_class, NEW.autonomy, NEW.affiliation, NEW.workloads, NEW.enrolled_at)
         IS NOT DISTINCT FROM (OLD.node_class, OLD.autonomy, OLD.affiliation, OLD.workloads, OLD.enrolled_at) THEN
    RETURN NEW;  -- an end of custody only removes authority
  END IF;
  IF portal_at_hub()
     AND (OLD.assigned_to IS NULL OR OLD.revoked_at IS NOT NULL
          OR EXISTS (SELECT 1 FROM portal_slot_restamps
                      WHERE slot_id = OLD.slot_id AND assignment_id IS NOT DISTINCT FROM OLD.assignment_id)) THEN
    RETURN NEW;  -- an assignment the hub re-stamped, or a slot with no live assignment
  END IF;
  IF portal_slot_owner_site(OLD.idx) IS DISTINCT FROM portal_site() THEN
    RAISE EXCEPTION USING ERRCODE = 'GP001',
      MESSAGE = format('slot %s: its enrolment record is written only by an enrolment at the site that owns it (%s), or a re-stamp at the hub; this is site %s',
                       OLD.slot_id, coalesce(portal_slot_owner_site(OLD.idx), 'none named'), portal_site());
  END IF;
  IF EXISTS (SELECT 1 FROM portal_slot_restamps
              WHERE slot_id = OLD.slot_id AND assignment_id IS NOT DISTINCT FROM OLD.assignment_id) THEN
    RAISE EXCEPTION USING ERRCODE = 'GP004',
      MESSAGE = format('slot %s: the hub re-stamped this assignment''s enrolment record', OLD.slot_id),
      HINT = 'a new enrolment of the slot needs a new assignment of it';
  END IF;
  RETURN NEW;
END $$;

-- The three functions that write the record, each holding the marker for its
-- one write (bodies as in versions 10 and 11 otherwise).
CREATE OR REPLACE FUNCTION portal_slot_enrolment_put(p_slot text, p_by text, p_class text, p_autonomy text,
                                                     p_affiliation text, p_workloads text, p_at bigint)
RETURNS integer
LANGUAGE plpgsql AS $$
DECLARE
  n integer;
BEGIN
  PERFORM portal_enrolment_write_begin();
  UPDATE slots SET enrolled_by = p_by, node_class = p_class, autonomy = p_autonomy,
                   affiliation = p_affiliation, workloads = p_workloads, enrolled_at = p_at
   WHERE slot_id = p_slot AND assigned_to IS NOT NULL AND revoked_at IS NULL;
  GET DIAGNOSTICS n = ROW_COUNT;
  PERFORM portal_enrolment_write_end();
  RETURN n;
END $$;

CREATE OR REPLACE FUNCTION portal_end_custody(p_anchor text, p_before bigint DEFAULT NULL)
RETURNS integer
LANGUAGE plpgsql AS $$
DECLARE
  n integer;
BEGIN
  PERFORM portal_enrolment_write_begin();
  UPDATE slots SET enrolled_by = NULL
   WHERE enrolled_by = p_anchor
     AND (p_before IS NULL OR enrolled_at IS NULL OR enrolled_at < p_before);
  GET DIAGNOSTICS n = ROW_COUNT;
  PERFORM portal_enrolment_write_end();
  RETURN n;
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
  PERFORM portal_enrolment_write_begin();
  UPDATE slots SET affiliation = p_to WHERE slot_id = p_slot AND affiliation = p_from;
  GET DIAGNOSTICS n = ROW_COUNT;
  PERFORM portal_enrolment_write_end();
  RETURN n;
END $$;

-- The grant half of a machine affiliation repair: at the hub only (inventory
-- row P13; the slots' half is portal_restamp_affiliation). Returns the rows
-- changed, 0 when the grant no longer holds p_from.
CREATE FUNCTION portal_repair_grant_affiliation(p_custodian text, p_from text, p_to text)
RETURNS integer
LANGUAGE plpgsql AS $$
DECLARE n integer;
BEGIN
  IF NOT portal_at_hub() THEN
    RAISE EXCEPTION USING ERRCODE = 'GP001',
      MESSAGE = format('a machine grant''s affiliation is repaired only at the hub (%s); this portal is at %s',
                       coalesce(portal_hub_site(), 'no hub recorded'), portal_site()),
      HINT    = 'run the repair at the hub; while it is cut off, it waits until the link returns';
  END IF;
  UPDATE machine_grants SET affiliation = p_to WHERE custodian = p_custodian AND affiliation = p_from;
  GET DIAGNOSTICS n = ROW_COUNT;
  RETURN n;
END $$;

-- Each function above resolves every name through pg_catalog, the registry's
-- schema and then pg_temp, whatever search_path the caller has.
DO $$
DECLARE f text;
BEGIN
  FOREACH f IN ARRAY ARRAY[
    'portal_slot_owner_site(bigint)',
    'portal_require_slot_owner_site(bigint,text,text)',
    'portal_slot_owner_refuse()',
    'portal_site_name_kept()',
    'portal_truncate_refuse()',
    'portal_slot_enrolment_refuse()',
    'portal_enrolment_write_begin()',
    'portal_enrolment_write_end()',
    'portal_slot_enrolment_put(text,text,text,text,text,text,bigint)',
    'portal_end_custody(text,bigint)',
    'portal_restamp_affiliation(text,text,text,text)',
    'portal_repair_grant_affiliation(text,text,text)'
  ] LOOP
    EXECUTE format('ALTER FUNCTION %s SET search_path = pg_catalog, %I, pg_temp', f, current_schema());
  END LOOP;
END $$;
