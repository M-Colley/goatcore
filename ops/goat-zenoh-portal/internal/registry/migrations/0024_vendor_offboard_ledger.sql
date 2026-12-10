-- Schema version 24: an org's offboarding holds at every site (inventory row
-- P8; design island-mode-multi-writer.md §3.1 class 3, §5.2).
--
-- Offboarding deletes the org's row (DeleteVendor). A trigger on vendors,
-- firing on this site's own deletes only, appends a goat_revocations row of
-- kind portal.vendor naming the org's id, after the row's delete and in its
-- transaction. The id, not the prefix: a prefix back in the pool names a new
-- org with a new id, and a replay of the old row (a resync of the ledger)
-- leaves that org. At another site the org's row may meet a later edit there,
-- and the delete arriving does not remove it; the ledger row arriving after it
-- does: a trigger on goat_revocations, ENABLE ALWAYS so it runs in Spock's
-- apply as well as here, deletes the org with that id. That delete is a
-- trigger's own (pg_trigger_depth() > 1) and appends no second ledger row.
--
-- Spock's apply runs with session_replication_role = replica, where
-- foreign-key actions do not run, so an org row deleted there, by the ledger
-- row's arrival or by the delete itself arriving, would leave the rows that
-- reference it. A third trigger, also ENABLE ALWAYS, deletes them under that
-- role: the org's topics with their schemas and code examples, its envelope,
-- its topic activity and its API keys. vendor_progress has no foreign key
-- (local, version 5) and keeps its rows. The hub's re-issue of an org row
-- (portal_resave_vendor) deletes and re-inserts it under the same role and
-- keeps every row that references it.

-- Every kind of the portal's ledger.
ALTER TABLE goat_revocations DROP CONSTRAINT goat_revocations_kind_check;
ALTER TABLE goat_revocations ADD CONSTRAINT goat_revocations_kind_check CHECK (kind IN (
    'portal.api_key',        -- a vendor_api_keys row retired (rotation, rekey, collect)
    'portal.grant',          -- a grants row revoked
    'portal.network_admin',  -- a machine_grants custodian's network-admin entitlement removed
    'portal.carriage_rule',  -- a carriage_rules row revoked
    'portal.vendor'          -- an org offboarded: its vendors row deleted
));

CREATE FUNCTION portal_vendor_offboarded() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF pg_trigger_depth() = 1 THEN
    PERFORM goat_revoke('portal.vendor', OLD.id);
  END IF;
  RETURN NULL;
END $$;
CREATE TRIGGER vendors_offboarded AFTER DELETE ON vendors
  FOR EACH ROW EXECUTE FUNCTION portal_vendor_offboarded();

CREATE FUNCTION portal_vendor_removed() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.kind = 'portal.vendor' AND NEW.action = 'revoke' THEN
    DELETE FROM vendors WHERE id = NEW.subject_id;
  END IF;
  RETURN NULL;
END $$;
CREATE TRIGGER goat_revocations_vendor_removed AFTER INSERT ON goat_revocations
  FOR EACH ROW EXECUTE FUNCTION portal_vendor_removed();
ALTER TABLE goat_revocations ENABLE ALWAYS TRIGGER goat_revocations_vendor_removed;

CREATE FUNCTION portal_vendor_rows_removed() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF current_setting('session_replication_role') = 'replica'
     AND coalesce(current_setting('goat.portal_resave_vendor', true), '') <> 'on' THEN
    DELETE FROM topic_schemas WHERE topic_id IN (SELECT id FROM topics WHERE vendor_prefix = OLD.prefix);
    DELETE FROM topic_code_examples WHERE topic_id IN (SELECT id FROM topics WHERE vendor_prefix = OLD.prefix);
    DELETE FROM topics WHERE vendor_prefix = OLD.prefix;
    DELETE FROM envelopes WHERE anchor = OLD.prefix;
    DELETE FROM vendor_topic_activity WHERE prefix = OLD.prefix;
    DELETE FROM vendor_api_keys WHERE vendor_id = OLD.id;
  END IF;
  RETURN NULL;
END $$;
CREATE TRIGGER vendors_rows_removed AFTER DELETE ON vendors
  FOR EACH ROW EXECUTE FUNCTION portal_vendor_rows_removed();
ALTER TABLE vendors ENABLE ALWAYS TRIGGER vendors_rows_removed;

-- Version 5's re-issue, marked so the trigger above keeps the org's rows.
CREATE OR REPLACE FUNCTION portal_resave_vendor(p_id text) RETURNS void
LANGUAGE plpgsql AS $$
BEGIN
  SET LOCAL session_replication_role = replica;
  CREATE TEMP TABLE r_v ON COMMIT DROP AS SELECT * FROM vendors WHERE id = p_id;
  IF NOT EXISTS (SELECT 1 FROM r_v) THEN
    RAISE EXCEPTION USING ERRCODE = 'P0002', MESSAGE = format('org row %s is not here', p_id);
  END IF;
  PERFORM set_config('goat.portal_resave_vendor', 'on', true);
  DELETE FROM vendors WHERE id = p_id;
  PERFORM set_config('goat.portal_resave_vendor', 'off', true);
  INSERT INTO vendors SELECT * FROM r_v;
END $$;

-- Each function above resolves every name through pg_catalog, the registry's
-- schema and then pg_temp, whatever search_path the caller has (version 18).
-- CREATE OR REPLACE clears the setting version 18 gave portal_resave_vendor,
-- so it is set again here.
DO $$
DECLARE f text;
BEGIN
  FOREACH f IN ARRAY ARRAY['portal_vendor_offboarded()', 'portal_vendor_removed()',
                           'portal_vendor_rows_removed()', 'portal_resave_vendor(text)'] LOOP
    EXECUTE format('ALTER FUNCTION %s SET search_path = pg_catalog, %I, pg_temp', f, current_schema());
  END LOOP;
END $$;
