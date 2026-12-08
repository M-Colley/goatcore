-- The portal registry's own record of the goatnet's hub at this site (design
-- island-mode-multi-writer.md §5.2), installed into the registry's database
-- (portal_registry, or goat_admin with admin_stores_shared_database, ADR 1296)
-- by the goat-zenoh-portal-store role as the database's postgres role
-- (tasks/hub-record.yml), which then writes the hub's row from goatnet_hub_site
-- and goatnet_hub_epoch and this site's name from goatnet_site, and lets the
-- portal's login call the readers.
--
-- The schema, the tables and the readers belong to the installer, the role
-- running this file. The portal owns its database, so the record is in a
-- schema of its own, and this file refuses to install over a schema, table or
-- function that another role made. The one exception is the enrolment
-- writers' mark: enrolment_mark() and enrolment_unmark() run as
-- goat_installer_mark, a role this file makes and keeps without login,
-- members or attributes, which may write enrolment_marks and nothing else.
-- No other role reads or writes the tables; only the role the installer names
-- calls the functions, each with a fixed search_path. Nothing here is in a
-- replication set: each site keeps its own rows. The portal's hub checks
-- (portal_hub_site(), portal_hub_epoch(), schema version 11), its site
-- (portal_site()) and the enrolment guard's mark (schema version 13) read only
-- these functions.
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

-- This site's own Spock node name, as the installer was given it: the
-- portal's site (registry schema version 13).
CREATE TABLE IF NOT EXISTS goat_installer.site (
  one  boolean PRIMARY KEY DEFAULT true CHECK (one),
  name text    NOT NULL CHECK (name <> '')
);
REVOKE ALL ON goat_installer.site FROM PUBLIC;

-- This site's name, or NULL when the installer names none.
CREATE OR REPLACE FUNCTION goat_installer.site_name() RETURNS text
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, goat_installer, pg_temp AS $$
  SELECT name FROM goat_installer.site;
$$;

REVOKE ALL ON FUNCTION goat_installer.site_name() FROM PUBLIC;

-- The mark the portal's enrolment writers hold for their one write (registry
-- schema version 13): a row of this table naming the session and its
-- transaction. Only mark() and unmark() write it, and they run as
-- goat_installer_mark, a role this file makes and keeps without login,
-- members or any attribute; only the role the installer names calls them, or
-- the reader enrolment_marked(). A mark is for its own transaction only.
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'goat_installer_mark') THEN
    BEGIN
      CREATE ROLE goat_installer_mark NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT
        NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 0;
    EXCEPTION WHEN duplicate_object OR unique_violation THEN
      NULL;  -- another database's install made it first
    END;
  END IF;
END $$;
-- The role is the server's, shared by every database: it is changed only when
-- it is not as made, so installs into several databases at once do not
-- contend for it. Two installs that both find it changed may meet on the
-- same row ("tuple concurrently updated"); the later one looks again.
DO $$
DECLARE m record;
BEGIN
  FOR attempt IN 1..5 LOOP
    BEGIN
      IF EXISTS (SELECT 1 FROM pg_catalog.pg_authid a WHERE a.rolname = 'goat_installer_mark'
                  AND (a.rolcanlogin OR a.rolsuper OR a.rolcreatedb OR a.rolcreaterole OR a.rolinherit
                       OR a.rolreplication OR a.rolbypassrls OR a.rolconnlimit <> 0 OR a.rolpassword IS NOT NULL)) THEN
        ALTER ROLE goat_installer_mark NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT
          NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 0 PASSWORD NULL;
      END IF;
      -- No role is its member, and it is a member of none.
      FOR m IN
        SELECT pg_catalog.pg_get_userbyid(a.roleid) AS granted, pg_catalog.pg_get_userbyid(a.member) AS member,
               pg_catalog.pg_get_userbyid(a.grantor) AS grantor
          FROM pg_catalog.pg_auth_members a
         WHERE a.roleid = 'goat_installer_mark'::pg_catalog.regrole OR a.member = 'goat_installer_mark'::pg_catalog.regrole
      LOOP
        EXECUTE pg_catalog.format('REVOKE %I FROM %I GRANTED BY %I CASCADE', m.granted, m.member, m.grantor);
      END LOOP;
      RETURN;
    EXCEPTION WHEN internal_error THEN
      IF attempt = 5 OR SQLERRM <> 'tuple concurrently updated' THEN
        RAISE;
      END IF;
      PERFORM pg_catalog.pg_sleep(0.05 * attempt);
    END;
  END LOOP;
END $$;
GRANT USAGE ON SCHEMA goat_installer TO goat_installer_mark;

CREATE TABLE IF NOT EXISTS goat_installer.enrolment_marks (
  backend integer PRIMARY KEY,
  xact    xid8    NOT NULL
);
REVOKE ALL ON goat_installer.enrolment_marks FROM PUBLIC;
GRANT SELECT, INSERT, UPDATE, DELETE ON goat_installer.enrolment_marks TO goat_installer_mark;

CREATE OR REPLACE FUNCTION goat_installer.enrolment_mark() RETURNS void
LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, goat_installer, pg_temp AS $$
  INSERT INTO goat_installer.enrolment_marks (backend, xact) VALUES (pg_backend_pid(), pg_current_xact_id())
  ON CONFLICT (backend) DO UPDATE SET xact = EXCLUDED.xact;
$$;

CREATE OR REPLACE FUNCTION goat_installer.enrolment_unmark() RETURNS void
LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, goat_installer, pg_temp AS $$
  DELETE FROM goat_installer.enrolment_marks WHERE backend = pg_backend_pid();
$$;

ALTER FUNCTION goat_installer.enrolment_mark() OWNER TO goat_installer_mark;
ALTER FUNCTION goat_installer.enrolment_unmark() OWNER TO goat_installer_mark;

-- Whether this session holds a mark taken in this transaction.
CREATE OR REPLACE FUNCTION goat_installer.enrolment_marked() RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, goat_installer, pg_temp AS $$
  SELECT EXISTS (SELECT 1 FROM goat_installer.enrolment_marks
                  WHERE backend = pg_backend_pid() AND xact = pg_current_xact_id_if_assigned());
$$;

REVOKE ALL ON FUNCTION goat_installer.enrolment_mark(), goat_installer.enrolment_unmark(),
  goat_installer.enrolment_marked() FROM PUBLIC;

-- Every object in the schema is the installer's, but for mark() and unmark(),
-- which are goat_installer_mark's; otherwise nothing above is kept.
-- The Spock node a replicated change being applied in this session came from
-- (schema version 22, the check at Spock's apply; ADR 1205 D10 reads it the
-- same way in the kratos database, ops/postgres/spock/hub-authority/kratos.sql).
-- NULL for a local write. Inside Spock's apply the server sets this backend's
-- backend_type to "spock apply <database oid>:<subscription id>", and the
-- subscription's sub_origin is the node it receives from. A re-seed's table
-- copy is a client backend with an origin session: its node is the provider of
-- the subscription that the registry's goat_reseed_copy names for this session's
-- role and application_name, which the re-seed writes (ops/scripts/spock-reseed.py).
-- The registry is in schema portal_registry where it shares goat_admin with the
-- other admin stores (ADR 1296), otherwise in its own database's public schema.
-- Anything else reads 'unknown'. Runs as the installer, which reads the spock
-- catalogs. Besides the installer, only the installer's owner role for the
-- registry's tables (portal_db_owner, which cannot log in) may call it, with
-- forwards_origins(), hub_site() and site_name() (goat-zenoh-portal-store
-- tasks/hub-record.yml): Spock runs a table's apply triggers (schema version
-- 22) as the table's owner. The portal's login may not call it, and a registry
-- whose tables the login owns is refused where it replicates.
CREATE OR REPLACE FUNCTION goat_installer.sending_node() RETURNS text
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
  btype text;
  sub   text;
  node  text;
  copy  regclass := coalesce(pg_catalog.to_regclass('portal_registry.goat_reseed_copy'),
                             pg_catalog.to_regclass('public.goat_reseed_copy'));
BEGIN
  IF NOT pg_catalog.pg_replication_origin_session_is_setup() THEN
    RETURN NULL;
  END IF;
  IF pg_catalog.to_regclass('spock.subscription') IS NULL THEN
    RETURN 'unknown';
  END IF;
  SELECT a.backend_type INTO btype FROM pg_catalog.pg_stat_activity a WHERE a.pid = pg_catalog.pg_backend_pid();
  sub := pg_catalog.substring(btype, '^spock apply [0-9]+:([0-9]+)$');
  IF sub IS NULL THEN
    IF btype <> 'client backend'
       OR (SELECT c.relkind FROM pg_catalog.pg_class c WHERE c.oid = copy) IS DISTINCT FROM 'r' THEN
      RETURN 'unknown';
    END IF;
    EXECUTE pg_catalog.format('SELECT n.node_name::text FROM %s m
               JOIN spock.subscription s ON s.sub_name = m.sub_name
               JOIN spock.node n ON n.node_id = s.sub_origin
              WHERE m.copy_user = session_user
                AND pg_catalog.left(m.sub_name || ''_copy'', 63) = pg_catalog.current_setting(''application_name'')', copy)
      INTO node;
    RETURN coalesce(node, 'unknown');
  END IF;
  EXECUTE 'SELECT n.node_name::text FROM spock.subscription s JOIN spock.node n ON n.node_id = s.sub_origin WHERE s.sub_id = $1::oid'
    INTO node USING sub;
  RETURN coalesce(node, 'unknown');
END $$;

-- True when any subscription in this database forwards origins: the sending
-- node is then not always the node that made the commit (ADR 1205 D9).
CREATE OR REPLACE FUNCTION goat_installer.forwards_origins() RETURNS boolean
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
  f boolean;
BEGIN
  IF pg_catalog.to_regclass('spock.subscription') IS NULL THEN
    RETURN false;
  END IF;
  EXECUTE 'SELECT EXISTS (SELECT 1 FROM spock.subscription WHERE coalesce(pg_catalog.cardinality(sub_forward_origins), 0) > 0)'
    INTO f;
  RETURN f;
END $$;
REVOKE ALL ON FUNCTION goat_installer.sending_node(), goat_installer.forwards_origins() FROM PUBLIC;

-- A role with USAGE on the schema may call only the functions granted to it by
-- name: no function here, including one added later, is PUBLIC's to execute
-- (a function's default ACL grants EXECUTE to PUBLIC); otherwise nothing above
-- is kept.
DO $$
DECLARE f text;
BEGIN
  SELECT pg_catalog.string_agg(p.oid::regprocedure::text, ', ') INTO f
    FROM pg_catalog.pg_proc p
   WHERE p.pronamespace = 'goat_installer'::regnamespace
     AND (p.proacl IS NULL OR EXISTS (SELECT 1 FROM pg_catalog.aclexplode(p.proacl) a
                                       WHERE a.grantee = 0 AND a.privilege_type = 'EXECUTE'));
  IF f IS NOT NULL THEN
    RAISE EXCEPTION 'goat_installer: PUBLIC may execute %; revoke it where the function is made', f;
  END IF;
END $$;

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
    IF o.owner <> (SELECT r.oid FROM pg_catalog.pg_roles r WHERE r.rolname = current_user)
       AND NOT (o.what IN ('function goat_installer.enrolment_mark', 'function goat_installer.enrolment_unmark')
                AND o.owner = 'goat_installer_mark'::pg_catalog.regrole) THEN
      RAISE EXCEPTION USING ERRCODE = 'insufficient_privilege',
        MESSAGE = pg_catalog.format('%s is owned by %s, not by %s; the hub record is installed only into objects its installer made',
                         o.what, pg_catalog.pg_get_userbyid(o.owner), current_user),
        HINT = 'drop the goat_installer schema as the postgres role and run the goat-zenoh-portal-store role again';
    END IF;
  END LOOP;
END $$;

COMMIT;
