-- Registry schema version 19: slot_leaves replicates (design
-- island-mode-multi-writer.md §5.3; inventory P43, P44).
--
-- Each leaf row is class 1: a new leaf's id is a uuid made at the site that writes it,
-- so rows written at two sites never share a key. superseded_at is class 2:
-- it is set once, from NULL, in the same transaction as the slot write that
-- owns the slot (rotate, collect, claim, relink, revoke, rr3p-reissue). The
-- table is in the registry's replication set, so a site that later holds a
-- slot's range sees every leaf still valid for it, and the reuse quarantine
-- (slotReusableSQL) keeps that slot out of the free pool there too.

-- Before this version the peering list already carried slot_leaves, so a
-- peered goatnet holds the same leaf rows at every site, and each site
-- migrates on its own. An existing leaf's id is therefore made from its
-- content, which every site holds alike, never from the site that migrates:
-- 'l:' and the md5 of slot, generation, serial, not_after and issued_at. A
-- new leaf takes a uuid, which never has that form.
--
-- Two rows with that content are one leaf recorded twice (two sites each
-- recorded it, or each backfilled it, under their own numbers). They become
-- one row, carrying whatever either copy had set: the earliest supersede, the
-- identity, the late flag and the custodian. Every site holds the same copies,
-- so every site keeps the same row.
ALTER TABLE slot_leaves ALTER COLUMN id DROP IDENTITY IF EXISTS;
WITH leaf AS (
  SELECT id, first_value(id) OVER w AS keep,
         min(superseded_at) OVER w AS superseded_at,
         max(issued_for_identity) OVER w AS issued_for_identity,
         max(issued_for_custodian) OVER w AS issued_for_custodian,
         max(late_attributed) OVER w AS late_attributed,
         count(*) OVER w AS copies
  FROM slot_leaves
  WINDOW w AS (PARTITION BY slot_id, generation, serial, not_after, issued_at ORDER BY id
               ROWS BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED FOLLOWING)
), kept AS (
  UPDATE slot_leaves l
  SET superseded_at = leaf.superseded_at, issued_for_identity = leaf.issued_for_identity,
      issued_for_custodian = leaf.issued_for_custodian, late_attributed = leaf.late_attributed
  FROM leaf WHERE l.id = leaf.id AND leaf.id = leaf.keep AND leaf.copies > 1
  RETURNING l.id
)
DELETE FROM slot_leaves l USING leaf WHERE l.id = leaf.id AND leaf.id <> leaf.keep;
ALTER TABLE slot_leaves ALTER COLUMN id TYPE TEXT COLLATE "C"
  USING 'l:' || md5(slot_id || '|' || generation || '|' || serial || '|' || not_after || '|' || issued_at);
ALTER TABLE slot_leaves ALTER COLUMN id SET DEFAULT gen_random_uuid()::text;

-- A leaf row is never deleted, and an update changes only what the design
-- lets it change: superseded_at, once, from NULL; issued_for_identity, once,
-- from empty, by a late linkage, which also sets late_attributed; and
-- issued_for_custodian, which only the hub's start fill writes (versions 7
-- and 10: a handle becomes its anchor), so only at the hub, or applied from
-- it. Enabled ALWAYS, so a row applied from another site is held to the same
-- rule.
CREATE FUNCTION portal_slot_leaves_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION USING ERRCODE = 'GP001',
      MESSAGE = format('a slot leaf is never deleted (leaf %s of slot %s)', OLD.id, OLD.slot_id);
  END IF;
  IF (NEW.id, NEW.slot_id, NEW.generation, NEW.serial, NEW.not_before, NEW.not_after, NEW.issued_at)
     IS DISTINCT FROM (OLD.id, OLD.slot_id, OLD.generation, OLD.serial, OLD.not_before, OLD.not_after, OLD.issued_at)
  OR (NEW.superseded_at IS DISTINCT FROM OLD.superseded_at AND OLD.superseded_at IS NOT NULL)
  OR (NEW.issued_for_identity <> OLD.issued_for_identity AND OLD.issued_for_identity <> '')
  OR (NEW.issued_for_custodian <> OLD.issued_for_custodian
      AND current_setting('session_replication_role') <> 'replica' AND NOT portal_at_hub())
  OR (NEW.late_attributed <> OLD.late_attributed
      AND NOT (OLD.late_attributed = 0 AND NEW.late_attributed = 1
               AND OLD.issued_for_identity = '' AND NEW.issued_for_identity <> '')) THEN
    RAISE EXCEPTION USING ERRCODE = 'GP001',
      MESSAGE = format('slot leaf %s of slot %s: only superseded_at and a late identity are set, each once, and the custodian only at the hub',
                       OLD.id, OLD.slot_id);
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER slot_leaves_guard BEFORE UPDATE OR DELETE ON slot_leaves
  FOR EACH ROW EXECUTE FUNCTION portal_slot_leaves_guard();
ALTER TABLE slot_leaves ENABLE ALWAYS TRIGGER slot_leaves_guard;

-- The guard reads the registry's own tables and functions whatever temporary
-- table a session has (version 18).
DO $$
BEGIN
  EXECUTE pg_catalog.format('ALTER FUNCTION portal_slot_leaves_guard() SET search_path = pg_catalog, %I, pg_temp', current_schema());
END $$;
