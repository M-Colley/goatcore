-- Schema version 26: an org's prefix is not an index (design
-- island-mode-multi-writer.md §3.1, class 4: each secondary unique index
-- becomes the primary key or is removed).
--
-- From version 5 the org's key is a uuid made at the creating site and the
-- prefix was a unique index beside it. Two sites that each registered an org
-- under one prefix while cut off then each refused the other's row on apply
-- (23505 on vendors_prefix_key, logged in spock.exception_log) and kept
-- different orgs for good. Now:
--   - a site still refuses a second org under a prefix it holds: a trigger
--     takes a lock on the prefix and raises the same unique violation. Spock's
--     apply fires no ordinary trigger, so the other site's org is taken;
--   - an org held under one prefix by more than one row is one entry of the
--     resolution queue (value_collisions). The hub resolves it by deleting the
--     losing org by id; the delete replicates;
--   - what references an org references its id: topics and envelopes carry
--     vendor_id, filled from the prefix when a site writes the row, so that
--     delete takes the losing org's rows and no other's. vendor_topic_activity
--     is local (registry.LocalTables) and loses its foreign key, as
--     vendor_progress did at version 5.

-- ---------------------------------------------------------------- references by id
ALTER TABLE topics ADD COLUMN vendor_id TEXT COLLATE "C";
UPDATE topics t SET vendor_id = v.id FROM vendors v WHERE v.prefix = t.vendor_prefix;
ALTER TABLE envelopes ADD COLUMN vendor_id TEXT COLLATE "C";
UPDATE envelopes e SET vendor_id = v.id FROM vendors v WHERE v.prefix = e.anchor;

DO $$
DECLARE r record;
BEGIN
  FOR r IN SELECT conrelid::regclass AS tbl, conname FROM pg_constraint
            WHERE contype = 'f' AND confrelid = 'vendors'::regclass
              AND confkey <> (SELECT ARRAY[attnum] FROM pg_attribute
                               WHERE attrelid = 'vendors'::regclass AND attname = 'id') LOOP
    EXECUTE format('ALTER TABLE %s DROP CONSTRAINT %I', r.tbl, r.conname);
  END LOOP;
END $$;

ALTER TABLE topics ALTER COLUMN vendor_id SET NOT NULL,
  ADD CONSTRAINT topics_vendor_id_fkey FOREIGN KEY (vendor_id) REFERENCES vendors(id) ON DELETE CASCADE;
ALTER TABLE envelopes ALTER COLUMN vendor_id SET NOT NULL,
  ADD CONSTRAINT envelopes_vendor_id_fkey FOREIGN KEY (vendor_id) REFERENCES vendors(id) ON DELETE CASCADE;
CREATE INDEX topics_vendor_id_idx ON topics (vendor_id);

-- The org a row written at this site belongs to: the one org this site holds
-- under the prefix. A prefix this site holds under no org, or under more than
-- one (a queue entry not yet resolved), refuses the write.
CREATE FUNCTION portal_org_id_for_prefix(p_prefix text) RETURNS text
LANGUAGE plpgsql STABLE AS $$
DECLARE ids text[];
BEGIN
  SELECT array_agg(id) INTO ids FROM vendors WHERE prefix = p_prefix;
  IF ids IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'foreign_key_violation',
      MESSAGE = format('no org holds the prefix %s', p_prefix);
  END IF;
  IF cardinality(ids) > 1 THEN
    RAISE EXCEPTION USING ERRCODE = 'cardinality_violation',
      MESSAGE = format('%s orgs hold the prefix %s: resolve its queue entry first', cardinality(ids), p_prefix);
  END IF;
  RETURN ids[1];
END $$;

CREATE FUNCTION portal_topic_org_id() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.vendor_id IS NULL THEN
    NEW.vendor_id := portal_org_id_for_prefix(NEW.vendor_prefix);
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER topics_org_id BEFORE INSERT ON topics
  FOR EACH ROW EXECUTE FUNCTION portal_topic_org_id();

CREATE FUNCTION portal_envelope_org_id() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.vendor_id IS NULL THEN
    NEW.vendor_id := portal_org_id_for_prefix(NEW.anchor);
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER envelopes_org_id BEFORE INSERT ON envelopes
  FOR EACH ROW EXECUTE FUNCTION portal_envelope_org_id();

-- The one org a statement naming an org by its prefix acts on: NULL when no
-- org holds the prefix (the statement then matches nothing, as before), and
-- cardinality_violation while more than one does, so an approve, a delete, a
-- bundle or any other change by prefix touches neither org until the hub
-- resolves the queue entry.
CREATE FUNCTION portal_org_id_held(p_prefix text) RETURNS text
LANGUAGE plpgsql STABLE AS $$
DECLARE ids text[];
BEGIN
  SELECT array_agg(id) INTO ids FROM vendors WHERE prefix = p_prefix;
  IF cardinality(ids) > 1 THEN
    RAISE EXCEPTION USING ERRCODE = 'cardinality_violation',
      MESSAGE = format('%s orgs hold the prefix %s: resolve its queue entry first', cardinality(ids), p_prefix);
  END IF;
  RETURN ids[1];
END $$;

-- Version 24's removal of an org's rows where Spock applies its delete (no
-- foreign-key cascade there) goes by the org's id, since another org can hold
-- the same prefix: the hub's delete of the losing org leaves the other's
-- topics, schemas, code examples and envelope. The activity rows are this
-- site's own and keyed by prefix; they go only when no org holds it any more.
CREATE OR REPLACE FUNCTION portal_vendor_rows_removed() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF current_setting('session_replication_role') = 'replica'
     AND coalesce(current_setting('goat.portal_resave_vendor', true), '') <> 'on' THEN
    DELETE FROM topic_schemas WHERE topic_id IN (SELECT id FROM topics WHERE vendor_id = OLD.id);
    DELETE FROM topic_code_examples WHERE topic_id IN (SELECT id FROM topics WHERE vendor_id = OLD.id);
    DELETE FROM topics WHERE vendor_id = OLD.id;
    DELETE FROM envelopes WHERE vendor_id = OLD.id;
    IF NOT EXISTS (SELECT 1 FROM vendors WHERE prefix = OLD.prefix) THEN
      DELETE FROM vendor_topic_activity WHERE prefix = OLD.prefix;
    END IF;
    DELETE FROM vendor_api_keys WHERE vendor_id = OLD.id;
  END IF;
  RETURN NULL;
END $$;

-- ---------------------------------------------------------------- one org per prefix at a site
-- The prefix keeps an index of the same name, no longer unique, so a conflict
-- Spock logged on it before this version still reads its value in the queue
-- (portal_value_collisions finds a logged constraint's columns by its name).
ALTER TABLE vendors DROP CONSTRAINT vendors_prefix_key;
CREATE INDEX vendors_prefix_key ON vendors (prefix);

-- The lock makes two writers at this site take the prefix one after the
-- other; each statement in the function reads with a snapshot taken after the
-- lock is held, so the second sees the first org.
CREATE FUNCTION portal_org_prefix_once() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'UPDATE' AND NEW.prefix = OLD.prefix THEN
    RETURN NEW;
  END IF;
  PERFORM pg_advisory_xact_lock(hashtextextended('goat-portal-org-prefix:' || NEW.prefix, 0));
  IF EXISTS (SELECT 1 FROM vendors WHERE prefix = NEW.prefix AND id <> NEW.id) THEN
    RAISE EXCEPTION USING ERRCODE = 'unique_violation', CONSTRAINT = 'vendors_prefix_key',
      MESSAGE = 'duplicate key value violates unique constraint "vendors_prefix_key"',
      DETAIL = format('Key (prefix)=(%s) already exists.', NEW.prefix);
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER vendors_prefix_once BEFORE INSERT OR UPDATE OF prefix ON vendors
  FOR EACH ROW EXECUTE FUNCTION portal_org_prefix_once();

-- ---------------------------------------------------------------- the queue
-- One entry per prefix more than one org holds, naming the orgs by id.
CREATE FUNCTION portal_org_prefix_collisions()
RETURNS TABLE (kind text, table_name text, value text, detail text, remote_origin text, logged_at timestamptz)
LANGUAGE sql STABLE AS $$
  SELECT 'collision'::text, 'vendors'::text, v.prefix::text,
         format('%s orgs under one prefix (%s); the hub deletes all but one by id',
                count(*), string_agg(v.id, ', ' ORDER BY v.id)),
         ''::text, NULL::timestamptz
    FROM vendors v
   GROUP BY v.prefix HAVING count(*) > 1
$$;

CREATE OR REPLACE VIEW value_collisions AS
  SELECT * FROM portal_value_collisions()
  UNION ALL
  SELECT * FROM portal_org_prefix_collisions();

-- Every function above resolves names through pg_catalog, the registry's
-- schema and then pg_temp, whatever search_path the caller has.
DO $$
DECLARE f text;
BEGIN
  FOREACH f IN ARRAY ARRAY['portal_vendor_rows_removed()', 'portal_org_id_for_prefix(text)', 'portal_org_id_held(text)', 'portal_topic_org_id()', 'portal_envelope_org_id()',
                           'portal_org_prefix_once()', 'portal_org_prefix_collisions()'] LOOP
    EXECUTE format('ALTER FUNCTION %s SET search_path = pg_catalog, %I, pg_temp', f, current_schema());
  END LOOP;
END $$;
