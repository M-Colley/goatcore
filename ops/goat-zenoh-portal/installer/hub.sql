-- The portal registry's own record of the goatnet's hub at this site (design
-- island-mode-multi-writer.md §5.2), installed into portal_registry by the
-- goat-zenoh-portal-store role as the database's postgres role
-- (tasks/hub-record.yml), which then writes the one row from goatnet_hub_site
-- and goatnet_hub_epoch and lets the portal's login call the two readers.
--
-- The schema, the table and the readers belong to the installer, the role
-- running this file. The portal owns its database, so the record is in a
-- schema of its own, and this file refuses to install over a schema, table or
-- reader that another role made. No other role reads or writes the table;
-- only the role the installer names calls the readers, which run as the
-- installer with a fixed search_path. Nothing here is in a replication set:
-- each site keeps its own row. The portal's hub checks (portal_hub_site(),
-- portal_hub_epoch(), schema version 11) read only these readers.
--
-- Idempotent: the installer runs it on every apply.

-- The installer runs this inside a database the portal's login owns, so
-- nothing here may resolve a name through a schema that login can write: the
-- search_path is pg_catalog alone, and every name outside it is qualified.
-- One transaction: a schema another role makes while this runs conflicts
-- with it, and the owner check runs after the CREATEs.
SET search_path = pg_catalog, pg_temp;
BEGIN;

-- The registry reads the hub only from readers that the database's bootstrap
-- role (oid 10, the role initdb made: postgres in the store role's container,
-- the role goat-zenoh-portal-store connects as) owns. Installed by any other
-- role, the record would be read as no hub, so the install stops here.
DO $$
BEGIN
  IF (SELECT r.oid FROM pg_catalog.pg_roles r WHERE r.rolname = current_user) <> 10::oid THEN
    RAISE EXCEPTION USING ERRCODE = 'insufficient_privilege',
      MESSAGE = pg_catalog.format('the hub record is installed by the database''s bootstrap role, not by %s', current_user),
      HINT = 'run hub.sql as the role initdb created, as goat-zenoh-portal-store does';
  END IF;
END $$;

CREATE SCHEMA IF NOT EXISTS goat_installer;
REVOKE ALL ON SCHEMA goat_installer FROM PUBLIC;

CREATE TABLE IF NOT EXISTS goat_installer.hub (
  one   boolean PRIMARY KEY DEFAULT true CHECK (one),
  site  text    NOT NULL CHECK (site <> ''),
  epoch text    CHECK (epoch <> '')
);
REVOKE ALL ON goat_installer.hub FROM PUBLIC;

-- The hub's Spock node name, or NULL when the installer names none.
CREATE OR REPLACE FUNCTION goat_installer.hub_site() RETURNS text
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, goat_installer, pg_temp AS $$
  SELECT site FROM goat_installer.hub;
$$;

-- The hub epoch as written, or NULL. The portal decides whether it is long
-- enough to count.
CREATE OR REPLACE FUNCTION goat_installer.hub_epoch() RETURNS text
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, goat_installer, pg_temp AS $$
  SELECT epoch FROM goat_installer.hub;
$$;

REVOKE ALL ON FUNCTION goat_installer.hub_site(), goat_installer.hub_epoch() FROM PUBLIC;

-- Every object in the schema is the installer's; otherwise nothing above is kept.
DO $$
DECLARE o record;
BEGIN
  FOR o IN
    SELECT 'schema goat_installer' AS what, nspowner AS owner
      FROM pg_catalog.pg_namespace WHERE nspname = 'goat_installer'
    UNION ALL
    SELECT 'object goat_installer.' || c.relname, c.relowner
      FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'goat_installer'
    UNION ALL
    SELECT 'function goat_installer.' || p.proname, p.proowner
      FROM pg_catalog.pg_proc p JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = 'goat_installer'
  LOOP
    IF o.owner <> (SELECT r.oid FROM pg_catalog.pg_roles r WHERE r.rolname = current_user) THEN
      RAISE EXCEPTION USING ERRCODE = 'insufficient_privilege',
        MESSAGE = pg_catalog.format('%s is owned by %s, not by %s; the hub record is installed only into objects its installer made',
                         o.what, pg_catalog.pg_get_userbyid(o.owner), current_user),
        HINT = 'drop the goat_installer schema as the postgres role and run the goat-zenoh-portal-store role again';
    END IF;
  END LOOP;
END $$;

COMMIT;
