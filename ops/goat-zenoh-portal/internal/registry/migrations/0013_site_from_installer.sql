-- Schema version 13: this site's name is the one the installer records at
-- this site (installer/hub.sql, goat_installer.site, written from
-- goatnet_site by the goat-zenoh-portal-store role), when it records one.
-- Every owner, range and hub check reads the site through portal_site(), so a
-- write of another name to the portal's own row (portal_site) changes none of
-- them. Where the installer records the goatnet's hub but no name for this
-- site, portal_site() refuses, and with it every write that reads the site. A
-- database where the installer records no hub reads its own row, as before. The enrolment writers' mark is the installer's too, where it has
-- made it (below).

-- The installer's name for this site, or NULL: read only from the installer's
-- own reader (portal_hub_reader_is_installed, schema version 11).
CREATE FUNCTION portal_installer_site() RETURNS text
LANGUAGE plpgsql STABLE AS $$
BEGIN
  IF NOT portal_hub_reader_is_installed('goat_installer.site_name()') THEN
    RETURN NULL;
  END IF;
  RETURN nullif(goat_installer.site_name(), '');
END $$;

-- Whether the site is the installer's alone: the installer's site reader is
-- installed and the installer records the goatnet's hub at this site.
CREATE FUNCTION portal_site_from_installer_only() RETURNS boolean
LANGUAGE sql STABLE AS $$
  SELECT portal_hub_reader_is_installed('goat_installer.site_name()') AND portal_hub_site() IS NOT NULL
$$;

-- Where the installer records the hub, the site is the installer's name, and
-- with no name recorded nothing that reads the site is taken. Elsewhere it is
-- the portal's own row, as before.
CREATE OR REPLACE FUNCTION portal_site() RETURNS text
LANGUAGE plpgsql STABLE AS $$
DECLARE v_site text := portal_installer_site();
BEGIN
  IF v_site IS NOT NULL THEN
    RETURN v_site;
  END IF;
  IF portal_site_from_installer_only() THEN
    RAISE EXCEPTION USING ERRCODE = 'object_not_in_prerequisite_state',
      MESSAGE = format('the installer records the goatnet''s hub (%s) in this database but no name for this site', portal_hub_site()),
      HINT = 'run the goat-zenoh-portal-store role with goatnet_site set to this site''s name';
  END IF;
  RETURN coalesce((SELECT site FROM portal_site), '');
END $$;

-- The mark the enrolment writers hold for their one write (schema version 12)
-- is the installer's, where it has made it (installer/hub.sql:
-- goat_installer.enrolment_mark(), enrolment_unmark() and enrolment_marked(),
-- run as a role without login); there a temporary table marks nothing. A
-- database without it keeps version 12's temporary table.
CREATE FUNCTION portal_enrolment_mark_is_installed() RETURNS boolean
LANGUAGE sql STABLE AS $$
  SELECT portal_hub_reader_is_installed('goat_installer.enrolment_marked()')
     AND EXISTS (SELECT 1 FROM pg_proc p JOIN pg_roles a ON a.oid = p.proowner
                  WHERE p.oid IN (to_regprocedure('goat_installer.enrolment_mark()'),
                                  to_regprocedure('goat_installer.enrolment_unmark()'))
                 HAVING count(*) = 2 AND bool_and(p.prosecdef AND NOT a.rolcanlogin AND NOT a.rolsuper))
$$;

CREATE FUNCTION portal_enrolment_marked() RETURNS boolean
LANGUAGE plpgsql STABLE AS $$
BEGIN
  IF portal_enrolment_mark_is_installed() THEN
    RETURN goat_installer.enrolment_marked();
  END IF;
  RETURN to_regclass('pg_temp.portal_enrolment_write') IS NOT NULL;
END $$;

CREATE OR REPLACE FUNCTION portal_enrolment_write_begin() RETURNS void
LANGUAGE plpgsql AS $$
BEGIN
  IF portal_enrolment_mark_is_installed() THEN
    PERFORM goat_installer.enrolment_mark();
  ELSE
    CREATE TEMPORARY TABLE IF NOT EXISTS portal_enrolment_write (held boolean) ON COMMIT DROP;
  END IF;
END $$;

CREATE OR REPLACE FUNCTION portal_enrolment_write_end() RETURNS void
LANGUAGE plpgsql AS $$
BEGIN
  IF portal_enrolment_mark_is_installed() THEN
    PERFORM goat_installer.enrolment_unmark();
  ELSE
    DROP TABLE IF EXISTS pg_temp.portal_enrolment_write;
  END IF;
END $$;

-- Version 12's enrolment guard, reading the mark through portal_enrolment_marked().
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
  IF NOT portal_enrolment_marked() THEN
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

-- Each function above resolves every name through pg_catalog, the registry's
-- schema and then pg_temp, whatever search_path the caller has.
DO $$
DECLARE f text;
BEGIN
  FOREACH f IN ARRAY ARRAY['portal_installer_site()', 'portal_site_from_installer_only()', 'portal_site()',
                           'portal_enrolment_mark_is_installed()',
                           'portal_enrolment_marked()', 'portal_enrolment_write_begin()',
                           'portal_enrolment_write_end()', 'portal_slot_enrolment_refuse()'] LOOP
    EXECUTE format('ALTER FUNCTION %s SET search_path = pg_catalog, %I, pg_temp', f, current_schema());
  END LOOP;
END $$;
