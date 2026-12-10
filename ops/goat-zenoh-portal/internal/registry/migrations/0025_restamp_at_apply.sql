-- Schema version 25: the hub's custody re-stamp holds at Spock's apply, the
-- remote half of version 10 (design island-mode-multi-writer.md §5.2). Version
-- 22 applies the owner's change of a slot's enrolment record wherever it
-- arrives, and keeps the owner's row against the hub's later one only by
-- last write wins. Within one assignment the hub's re-stamp overrides the
-- owner, and a newer assignment overrides any re-stamp of an older one:
--
--   OWNER     at any site, an owner's change of the record in an assignment
--             this site holds a re-stamp for keeps this site's record
--             (portal_apply_refused reason 'restamped'); a change that comes
--             with a new assignment, or only ends custody, applies.
--   RE-STAMP  at the slot's owner, a re-stamp arriving from the hub for the
--             slot's current assignment writes its values to the slot, so the
--             owner's own later write cannot keep it out by last write wins.
--             A re-stamp of an assignment the owner has since replaced is
--             kept as a record only, and the slot is queued in
--             portal_slot_reassert_due: the owner writes the slot again after
--             heal (portal_slot_reassert, run by spock-hub-directives), so a
--             site that kept the hub's later row takes the new assignment.
--
-- Nothing raises inside the apply (version 22).

ALTER TABLE portal_apply_refused DROP CONSTRAINT portal_apply_refused_reason_check;
ALTER TABLE portal_apply_refused ADD CONSTRAINT portal_apply_refused_reason_check
  CHECK (reason IN ('not_owner', 'not_hub', 'forwarding', 'unknown', 'restamped'));

-- Slots this site owns whose row another site may hold older than this
-- site's: a local table in no replication set, written by the apply and
-- emptied by portal_slot_reassert.
CREATE TABLE portal_slot_reassert_due (
  slot_id    text COLLATE "C" PRIMARY KEY,
  restamp_id text COLLATE "C" NOT NULL,
  queued_at  timestamptz      NOT NULL DEFAULT clock_timestamp()
);
REVOKE ALL ON portal_slot_reassert_due FROM PUBLIC;

CREATE OR REPLACE FUNCTION portal_slot_apply() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
  v_sender   text;
  v_reason   text;
  v_owner    boolean;
  v_refused  boolean := false;
  v_received jsonb;
  v_restamped boolean := false;
BEGIN
  IF current_setting('session_replication_role') <> 'replica' OR portal_apply_site() = '' THEN
    RETURN coalesce(NEW, OLD);  -- this site's own write: versions 10 and 12 check it
  END IF;
  v_sender := portal_sending_node();
  IF v_sender IS NULL THEN
    RETURN coalesce(NEW, OLD);  -- a superuser's own session in replica mode, not an apply
  END IF;
  v_reason := portal_apply_distrust(v_sender);

  IF TG_OP = 'DELETE' THEN
    IF v_reason IS NULL AND portal_node_is_site(v_sender, portal_slot_owner_site(OLD.idx)) THEN
      RETURN OLD;
    END IF;
    PERFORM portal_apply_refuse(TG_TABLE_NAME, OLD.slot_id, TG_OP, v_sender, coalesce(v_reason, 'not_owner'), to_jsonb(OLD));
    RETURN NULL;
  END IF;

  IF TG_OP = 'INSERT' THEN
    IF (NEW.assigned_to IS NULL AND NEW.assignment_id IS NULL AND NEW.identity_id IS NULL
        AND NEW.lifecycle_class = ''
        AND (NEW.enrolled_by, NEW.node_class, NEW.autonomy, NEW.affiliation, NEW.workloads, NEW.enrolled_at)
            IS NOT DISTINCT FROM (NULL::text, NULL::text, NULL::text, NULL::text, NULL::text, NULL::bigint))
       OR (v_reason IS NULL AND portal_node_is_site(v_sender, portal_slot_owner_site(NEW.idx))) THEN
      RETURN NEW;
    END IF;
    PERFORM portal_apply_refuse(TG_TABLE_NAME, NEW.slot_id, TG_OP, v_sender, coalesce(v_reason, 'not_owner'), to_jsonb(NEW));
    RETURN NULL;
  END IF;

  v_received := to_jsonb(NEW);
  v_owner := v_reason IS NULL AND portal_node_is_site(v_sender, portal_slot_owner_site(OLD.idx));
  IF (NEW.idx, NEW.slot_id) IS DISTINCT FROM (OLD.idx, OLD.slot_id) THEN
    NEW.idx := OLD.idx;
    NEW.slot_id := OLD.slot_id;
    v_refused := true;
  END IF;
  IF NOT v_owner THEN
    IF NEW.assigned_to IS NOT NULL AND NEW.assigned_to IS DISTINCT FROM OLD.assigned_to THEN
      NEW.assigned_to := OLD.assigned_to;  -- clearing it removes authority; a holder is the owner's to name
      v_refused := true;
    END IF;
    IF (NEW.assignment_id, NEW.identity_id, NEW.lifecycle_class)
       IS DISTINCT FROM (OLD.assignment_id, OLD.identity_id, OLD.lifecycle_class) THEN
      NEW.assignment_id   := OLD.assignment_id;
      NEW.identity_id     := OLD.identity_id;
      NEW.lifecycle_class := OLD.lifecycle_class;
      v_refused := true;
    END IF;
    IF NEW.revoked_at IS DISTINCT FROM OLD.revoked_at AND NOT (OLD.revoked_at IS NULL AND NEW.revoked_at IS NOT NULL) THEN
      NEW.revoked_at := OLD.revoked_at;  -- revoking removes authority; anything else is the owner's
      v_refused := true;
    END IF;
    IF (NEW.enrolled_by, NEW.node_class, NEW.autonomy, NEW.affiliation, NEW.workloads, NEW.enrolled_at)
       IS DISTINCT FROM (OLD.enrolled_by, OLD.node_class, OLD.autonomy, OLD.affiliation, OLD.workloads, OLD.enrolled_at)
       AND NOT (NEW.enrolled_by IS NULL
                AND (NEW.node_class, NEW.autonomy, NEW.affiliation, NEW.workloads, NEW.enrolled_at)
                    IS NOT DISTINCT FROM (OLD.node_class, OLD.autonomy, OLD.affiliation, OLD.workloads, OLD.enrolled_at))
       AND NOT (v_reason IS NULL AND portal_node_is_site(v_sender, portal_hub_site())
                AND (OLD.assigned_to IS NULL OR OLD.revoked_at IS NOT NULL
                     OR EXISTS (SELECT 1 FROM portal_slot_restamps
                                 WHERE slot_id = OLD.slot_id AND assignment_id IS NOT DISTINCT FROM OLD.assignment_id))) THEN
      NEW.enrolled_by := OLD.enrolled_by;
      NEW.node_class  := OLD.node_class;
      NEW.autonomy    := OLD.autonomy;
      NEW.affiliation := OLD.affiliation;
      NEW.workloads   := OLD.workloads;
      NEW.enrolled_at := OLD.enrolled_at;
      v_refused := true;
    END IF;
  END IF;
  -- Version 25: within one assignment the hub's re-stamp overrides the owner
  -- (version 10). An owner's change of the record in an assignment this site
  -- holds a re-stamp for was made before the owner saw it (the owner's own
  -- enrolment is refused once it has, GP004), so the record keeps this
  -- site's values. A change that comes with a new assignment starts a new
  -- record, and a custody end only removes authority: both apply. An owner
  -- that is itself the hub (by the sending node against this site's hub
  -- record) made the re-stamp: its change is the re-stamp's own record, an
  -- affiliation repair or a custodian-anchor stamp, and applies.
  IF v_owner
     AND NOT portal_node_is_site(v_sender, portal_hub_site())
     AND NEW.assignment_id IS NOT DISTINCT FROM OLD.assignment_id
     AND (NEW.enrolled_by, NEW.node_class, NEW.autonomy, NEW.affiliation, NEW.workloads, NEW.enrolled_at)
         IS DISTINCT FROM (OLD.enrolled_by, OLD.node_class, OLD.autonomy, OLD.affiliation, OLD.workloads, OLD.enrolled_at)
     AND NOT (NEW.enrolled_by IS NULL
              AND (NEW.node_class, NEW.autonomy, NEW.affiliation, NEW.workloads, NEW.enrolled_at)
                  IS NOT DISTINCT FROM (OLD.node_class, OLD.autonomy, OLD.affiliation, OLD.workloads, OLD.enrolled_at))
     AND EXISTS (SELECT 1 FROM portal_slot_restamps
                  WHERE slot_id = OLD.slot_id AND assignment_id IS NOT DISTINCT FROM OLD.assignment_id) THEN
    NEW.enrolled_by := OLD.enrolled_by;
    NEW.node_class  := OLD.node_class;
    NEW.autonomy    := OLD.autonomy;
    NEW.affiliation := OLD.affiliation;
    NEW.workloads   := OLD.workloads;
    NEW.enrolled_at := OLD.enrolled_at;
    v_restamped := true;
  END IF;
  IF v_restamped AND NOT v_refused THEN
    PERFORM portal_apply_refuse(TG_TABLE_NAME, OLD.slot_id, TG_OP, v_sender, 'restamped', v_received);
  ELSIF v_refused THEN
    PERFORM portal_apply_refuse(TG_TABLE_NAME, OLD.slot_id, TG_OP, v_sender, coalesce(v_reason, 'not_owner'), v_received);
  END IF;
  RETURN NEW;
END $$;

-- At the slot's owner, a re-stamp the hub's apply took (portal_restamp_apply
-- lets only the hub's through): its values for the current assignment, or the
-- owner's re-assert for a replaced one.
CREATE FUNCTION portal_restamp_applied() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
  v_assignment text;
BEGIN
  IF current_setting('session_replication_role') <> 'replica' OR portal_apply_site() = '' THEN
    RETURN NULL;  -- this site's own re-stamp: it wrote the slot itself
  END IF;
  IF NOT portal_node_is_site(portal_apply_site(), portal_slot_owner_site((SELECT idx FROM slots WHERE slot_id = NEW.slot_id))) THEN
    RETURN NULL;  -- not the owner: version 22 applies the hub's slot row that follows
  END IF;
  SELECT assignment_id INTO v_assignment FROM slots WHERE slot_id = NEW.slot_id;
  IF NOT FOUND THEN
    RETURN NULL;
  END IF;
  IF v_assignment IS NOT DISTINCT FROM NEW.assignment_id THEN
    UPDATE slots
       SET enrolled_by = NEW.enrolled_by, node_class = NEW.node_class, autonomy = NEW.autonomy,
           affiliation = NEW.affiliation, workloads = NEW.workloads
     WHERE slot_id = NEW.slot_id
       AND (enrolled_by, node_class, autonomy, affiliation, workloads)
           IS DISTINCT FROM (NEW.enrolled_by, NEW.node_class, NEW.autonomy, NEW.affiliation, NEW.workloads);
  ELSE
    INSERT INTO portal_slot_reassert_due (slot_id, restamp_id) VALUES (NEW.slot_id, NEW.id)
    ON CONFLICT (slot_id) DO UPDATE SET restamp_id = EXCLUDED.restamp_id, queued_at = clock_timestamp();
  END IF;
  RETURN NULL;
END $$;
CREATE TRIGGER portal_slot_restamps_applied AFTER INSERT ON portal_slot_restamps
  FOR EACH ROW EXECUTE FUNCTION portal_restamp_applied();
ALTER TABLE portal_slot_restamps ENABLE ALWAYS TRIGGER portal_slot_restamps_applied;

-- The owner's re-assert after heal: each queued slot this site still owns is
-- written again, unchanged, in this site's own transaction, so its row reaches
-- every site with a newer commit than the hub's re-stamp of the old
-- assignment. Run by spock-hub-directives, never inside an apply. Returns the
-- slots written. Each slot is its own subtransaction: one a local guard refuses
-- stays queued for the next run, with a warning that names it, and the others
-- are still written.
CREATE FUNCTION portal_slot_reassert() RETURNS integer
LANGUAGE plpgsql AS $$
DECLARE
  d record;
  n integer := 0;
BEGIN
  IF current_setting('session_replication_role') = 'replica' THEN
    RAISE EXCEPTION 'portal_slot_reassert runs in a site''s own session, not in a replica one';
  END IF;
  FOR d IN SELECT q.slot_id, s.idx FROM portal_slot_reassert_due q LEFT JOIN slots s ON s.slot_id = q.slot_id
            ORDER BY q.queued_at FOR UPDATE OF q LOOP
    BEGIN
      IF d.idx IS NOT NULL AND portal_node_is_site(portal_apply_site(), portal_slot_owner_site(d.idx)) THEN
        UPDATE slots SET generation = generation WHERE slot_id = d.slot_id;
        n := n + 1;
      END IF;
      DELETE FROM portal_slot_reassert_due WHERE slot_id = d.slot_id;
    EXCEPTION WHEN OTHERS THEN
      RAISE WARNING 'portal_slot_reassert: slot % stays queued: %', d.slot_id, SQLERRM;
    END;
  END LOOP;
  RETURN n;
END $$;

DO $$
DECLARE f text;
BEGIN
  FOREACH f IN ARRAY ARRAY['portal_slot_apply()', 'portal_restamp_applied()', 'portal_slot_reassert()'] LOOP
    EXECUTE format('ALTER FUNCTION %s SET search_path = pg_catalog, %I, pg_temp', f, current_schema());
  END LOOP;
END $$;
