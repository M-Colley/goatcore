-- ADR 1205 D10: only the goatnet's hub makes a platform admin.
--
-- A platform admin is an identity whose metadata_public.groups holds
-- "PLATFORM-ADMIN": the admin-managed groups, which are the authority
-- (ADR 1182 item 3). This guard reads only metadata_public->'groups'.
--
-- A grant is a row whose groups hold PLATFORM-ADMIN where the row this site
-- had did not, or a new row that holds it. For a grant:
--   - a local write at the hub: allowed;
--   - a local write at any other Spock site: refused with an error, so the
--     admin API or console that tried it reports it;
--   - a replicated row whose sending node is the hub: applied as is;
--   - a replicated row from any other node: applied without PLATFORM-ADMIN,
--     the rest of the row unchanged, and logged in goat_ceiling_refused.
-- A replicated grant is also treated as not from the hub, and stripped and
-- logged, when any subscription at this site forwards origins (non-empty
-- forward_origins): the sending node is then not always the node that made
-- the commit (ADR 1205 D9 requires forward_origins empty).
-- A site with no Spock node (a goatnet of one site) has no other site, so a
-- local grant there is allowed. A Spock site that names no hub refuses
-- every grant, local or replicated. Removing PLATFORM-ADMIN is never
-- touched: it is a revocation, which any site may make (ADR 1165 class 3).
--
-- The hub's name is read from this site's own configuration, the table
-- goat_hub_site, which the ory-narrow-repset role writes from
-- goatnet_hub_site as the installer (ADR 1205 D8): in no replication set,
-- and no other role may write it (a session setting would be settable by any
-- session). goatnet_hub_site is the hub's Spock node name as spock-mesh-peering
-- names it; ory-narrow-repset names the same site's node in this database
-- <name>_<database>, so either name, exactly, is the hub here
-- (goat_is_hub_node).
--
-- The sending node of a replicated row: inside Spock's apply, the backend's
-- pg_stat_activity.backend_type is "spock apply <database oid>:<subscription
-- id>". The server sets it; a client session reads "client backend". The
-- subscription's sub_origin is the node it receives from.
--
-- The table copy of a re-seed (ops/scripts/spock-reseed.py, `goatbuilder
-- join-node --reseed`) is the one other replicated write: Spock's sync worker
-- writes the copied rows through a client backend it opens, as the role the
-- subscription's connection string names, with application_name
-- <subscription>_copy and a replication origin session set up. Its rows come
-- from the subscription's provider only while goat_reseed_copy, a table
-- owned by postgres that no other role may read or write and that is in no
-- replication set, names that subscription and that role: the re-seed writes
-- the row before the copy, only when the provider is the hub, and deletes it
-- when the copy is over; a row a stopped re-seed left is deleted by the next
-- re-seed's first step, unless it names the subscription that re-seed copies
-- through while its copy is under way. A client backend with an origin
-- session that is not all of that reads 'unknown', and its grant is
-- stripped.
--
-- goat_ceiling_refused is in no replication set: each site keeps its own.
-- Each row holds the groups exactly as received and the id of the local
-- transaction that applied the grant. Spock's apply commits that
-- transaction with the sending node's commit timestamp, so once it has
-- committed, goat_ceiling_refused_stamp() copies that timestamp into
-- committed_at. The guard runs it at every refusal, and a reader runs it
-- before reading.
--
-- Installed into the kratos database at every Spock site, after the ADR 1193
-- guard (revocation-guard/kratos.sql). Idempotent.

CREATE TABLE IF NOT EXISTS public.goat_ceiling_refused (
  id              bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  at              timestamptz NOT NULL DEFAULT clock_timestamp(),
  identity_id     uuid        NOT NULL,
  op              text        NOT NULL,
  origin          text        NOT NULL,
  reason          text        NOT NULL CHECK (reason IN ('not_hub', 'forwarding', 'no_hub')),
  groups_received jsonb,
  grant_xid       xid8        NOT NULL DEFAULT pg_current_xact_id(),
  committed_at    timestamptz
);

-- This site's name for the hub (ADR 1205 D8): one row, in no replication
-- set, written only by the installer (ory-narrow-repset). Read through
-- goat_hub_name(), which runs as the installer.
CREATE TABLE IF NOT EXISTS public.goat_hub_site (
  one  boolean PRIMARY KEY DEFAULT true CHECK (one),
  name text    NOT NULL CHECK (name <> '')
);
REVOKE ALL ON public.goat_hub_site FROM PUBLIC;

CREATE OR REPLACE FUNCTION goat_hub_name() RETURNS text
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public AS $$
  SELECT name FROM public.goat_hub_site;
$$;

-- One row per subscription whose table copy is under way from the hub
-- (above). Written and deleted only by the re-seed, as a superuser.
CREATE TABLE IF NOT EXISTS public.goat_reseed_copy (
  sub_name  text        PRIMARY KEY,
  copy_user text        NOT NULL,
  at        timestamptz NOT NULL DEFAULT clock_timestamp()
);
REVOKE ALL ON public.goat_reseed_copy FROM PUBLIC;

-- Copies each refused grant's commit timestamp into committed_at once its
-- transaction has committed. Returns the number of rows stamped.
CREATE OR REPLACE FUNCTION goat_ceiling_refused_stamp() RETURNS integer
LANGUAGE plpgsql AS $$
DECLARE
  n integer;
BEGIN
  UPDATE public.goat_ceiling_refused r
     SET committed_at = t.ts
    FROM (SELECT id, pg_xact_commit_timestamp(grant_xid::xid) AS ts
            FROM public.goat_ceiling_refused
           WHERE committed_at IS NULL) t
   WHERE r.id = t.id AND t.ts IS NOT NULL;
  GET DIAGNOSTICS n = ROW_COUNT;
  RETURN n;
END $$;

-- The Spock node a replicated change being applied in this session came
-- from, or NULL for a local write, or 'unknown' when the apply backend's
-- subscription cannot be read, or for a client backend with an origin
-- session that is not a re-seed's table copy from the hub (above).
CREATE OR REPLACE FUNCTION goat_sending_node() RETURNS text
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, public AS $$
DECLARE
  btype text;
  sub   text;
  node  text;
BEGIN
  IF NOT pg_replication_origin_session_is_setup() THEN
    RETURN NULL;
  END IF;
  SELECT backend_type INTO btype FROM pg_stat_activity WHERE pid = pg_backend_pid();
  sub := substring(btype FROM '^spock apply [0-9]+:([0-9]+)$');
  IF to_regclass('spock.subscription') IS NULL THEN
    RETURN 'unknown';
  END IF;
  IF sub IS NULL THEN
    -- A re-seed's table copy: the marker names this session's subscription
    -- (application_name, at most 63 bytes) and its role.
    -- The function runs as its owner, so the privilege checked is the
    -- session's own.
    IF btype <> 'client backend' OR to_regclass('public.goat_reseed_copy') IS NULL
       OR NOT has_table_privilege(session_user, 'public.goat_reseed_copy', 'SELECT') THEN
      RETURN 'unknown';
    END IF;
    EXECUTE 'SELECT n.node_name::text FROM public.goat_reseed_copy m
               JOIN spock.subscription s ON s.sub_name = m.sub_name
               JOIN spock.node n ON n.node_id = s.sub_origin
              WHERE m.copy_user = session_user
                AND left(m.sub_name || ''_copy'', 63) = current_setting(''application_name'')'
      INTO node;
    RETURN coalesce(node, 'unknown');
  END IF;
  EXECUTE 'SELECT n.node_name::text FROM spock.subscription s JOIN spock.node n ON n.node_id = s.sub_origin WHERE s.sub_id = $1::oid'
    INTO node USING sub;
  RETURN coalesce(node, 'unknown');
END $$;

-- This site's own Spock node name, or NULL where Spock has no node here.
-- SECURITY DEFINER, owned by the installer, as goat_sending_node and
-- goat_forwards_origins are: every identity write runs them, and the role
-- Kratos writes as needs no access to schema spock or to replication
-- origins.
CREATE OR REPLACE FUNCTION goat_local_node() RETURNS text
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, public AS $$
DECLARE
  node text;
BEGIN
  IF to_regclass('spock.local_node') IS NULL THEN
    RETURN NULL;
  END IF;
  EXECUTE 'SELECT n.node_name::text FROM spock.local_node l JOIN spock.node n ON n.node_id = l.node_id' INTO node;
  RETURN node;
END $$;

-- True when node is site's node in this database: exactly site, or exactly
-- <site>_<this database>. Equality only, never a pattern, prefix or suffix,
-- so <site>_other or a name holding <site> is not that site.
CREATE OR REPLACE FUNCTION goat_node_is_site(node text, site text) RETURNS boolean
LANGUAGE sql STABLE SET search_path = pg_catalog, public AS $$
  SELECT coalesce(node = site OR node = site || '_' || current_database(), false);
$$;

-- True when node is the hub as this site's goat_hub_site names it. False
-- when no hub is named.
CREATE OR REPLACE FUNCTION goat_is_hub_node(node text) RETURNS boolean
LANGUAGE sql STABLE SET search_path = pg_catalog, public AS $$
  SELECT goat_node_is_site(node, goat_hub_name());
$$;

-- True when any subscription at this site forwards origins.
CREATE OR REPLACE FUNCTION goat_forwards_origins() RETURNS boolean
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, public AS $$
DECLARE
  f boolean;
BEGIN
  IF to_regclass('spock.subscription') IS NULL THEN
    RETURN false;
  END IF;
  EXECUTE 'SELECT EXISTS (SELECT 1 FROM spock.subscription WHERE coalesce(cardinality(sub_forward_origins), 0) > 0)'
    INTO f;
  RETURN f;
END $$;

CREATE OR REPLACE FUNCTION goat_platform_admin_ceiling() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
  hub    text    := goat_hub_name();
  had    boolean := TG_OP = 'UPDATE'
                    AND coalesce(OLD.metadata_public -> 'groups', '[]'::jsonb) ? 'PLATFORM-ADMIN';
  has    boolean := coalesce(NEW.metadata_public -> 'groups', '[]'::jsonb) ? 'PLATFORM-ADMIN';
  me     text;
  sender text;
  why    text;
BEGIN
  IF NOT has OR had THEN
    RETURN NEW;  -- not a grant
  END IF;
  me := goat_local_node();
  sender := goat_sending_node();
  IF sender IS NULL THEN
    -- A local write.
    IF me IS NULL THEN
      RETURN NEW;  -- no Spock node here: a goatnet of one site
    END IF;
    IF hub IS NULL THEN
      RAISE EXCEPTION 'platform admin refused at %: goat_hub_site names no hub at this site; set goatnet_hub_site and run the ory-narrow-repset role, which writes goat_hub_site', me
        USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF goat_is_hub_node(me) THEN
      RETURN NEW;
    END IF;
    RAISE EXCEPTION 'platform admin refused at %: only the hub (%) makes a platform admin', me, hub
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  -- A replicated row.
  IF hub IS NULL THEN
    why := 'no_hub';
  ELSIF goat_forwards_origins() THEN
    why := 'forwarding';
  ELSIF goat_is_hub_node(sender) THEN
    RETURN NEW;
  ELSE
    why := 'not_hub';
  END IF;
  INSERT INTO public.goat_ceiling_refused (identity_id, op, origin, reason, groups_received)
    VALUES (NEW.id, TG_OP, sender, why, NEW.metadata_public -> 'groups');
  IF jsonb_typeof(NEW.metadata_public -> 'groups') = 'array' THEN
    NEW.metadata_public := jsonb_set(
      NEW.metadata_public, '{groups}',
      (SELECT coalesce(jsonb_agg(g ORDER BY o), '[]'::jsonb)
         FROM jsonb_array_elements(NEW.metadata_public -> 'groups') WITH ORDINALITY AS e(g, o)
        WHERE g <> to_jsonb('PLATFORM-ADMIN'::text)));
  ELSE
    NEW.metadata_public := jsonb_set(NEW.metadata_public, '{groups}', '[]'::jsonb);
  END IF;
  PERFORM goat_ceiling_refused_stamp();
  RETURN NEW;
END $$;

DROP TRIGGER IF EXISTS goat_platform_admin_ceiling ON public.identities;
CREATE TRIGGER goat_platform_admin_ceiling BEFORE INSERT OR UPDATE ON public.identities
  FOR EACH ROW EXECUTE FUNCTION goat_platform_admin_ceiling();
ALTER TABLE public.identities ENABLE ALWAYS TRIGGER goat_platform_admin_ceiling;

-- ADR 1205 D6: a person's identity is edited only at the site that owns it.
--
-- The owner is metadata_admin.owner_site, a Spock node name as
-- spock-mesh-peering names the site; an identity with none recorded is the
-- hub's (goat_hub_site). A site is the owner when its node here is exactly
-- that name or exactly <name>_<this database> (goat_is_this_node), as
-- goat_is_hub_node reads the hub.
--
--   goat_owner_stamp      BEFORE INSERT: a new identity gets this site's
--                         name as owner_site, whatever the insert named (D5:
--                         the creating site owns it).
--   goat_owner_only       BEFORE UPDATE: at the owner, owner_site moves only
--                         through goat_transfer_owner (D5: the hub's
--                         transfer_owner directive, which the owner's
--                         spock-hub-directives carries out); an update that
--                         drops or empties owner_site keeps it (a Kratos PUT
--                         without metadata_admin), and one naming another
--                         site is refused. At any site but the owner, a change
--                         of traits or metadata_admin is refused, naming the
--                         owner, and so is a change of metadata_public other
--                         than removing groups (a removal is a revocation,
--                         which any site may make: ADR 1165 class 3). At the
--                         hub, adding or removing PLATFORM-ADMIN alone is
--                         also allowed: only the hub makes a platform admin
--                         (D10, goat_platform_admin_ceiling above), whoever
--                         owns the identity. Every other column (state, the
--                         ADR 1193 guard's; available_aal; updated_at) is
--                         left to Kratos and the guard. SQL NULL, jsonb
--                         null and {} are the same metadata (Kratos reads an
--                         absent column as null and writes it back so), and
--                         groups hold strings only.
--   goat_owner_creds      a constraint trigger, deferred to commit, AFTER
--                         DELETE of a credential: at any site but the owner,
--                         a transaction that leaves the identity without a
--                         credential type it had (a second factor reset) is
--                         refused, naming the owner. Kratos saves an
--                         identity by deleting every credential row and
--                         inserting them again in one transaction, so a
--                         save that keeps every type (a login's rehash, a
--                         lookup secret marked used, a password change at
--                         the person's own request) is not refused. A delete
--                         of the identity itself is a revocation and is not
--                         refused.
--
-- All three are ordinary triggers: they fire on this site's own writes and
-- not inside Spock's apply (session_replication_role = replica), so the
-- owner's changes reach every other site by replication unchanged.
-- Installed where Kratos's tables carry the columns read here.

CREATE OR REPLACE FUNCTION goat_is_this_node(name text) RETURNS boolean
LANGUAGE sql STABLE SET search_path = pg_catalog, public AS $$
  SELECT goat_node_is_site(goat_local_node(), name);
$$;

-- A metadata column as an object: SQL NULL, jsonb null and any non-object
-- read as {}.
CREATE OR REPLACE FUNCTION goat_meta_object(md jsonb) RETURNS jsonb
LANGUAGE sql IMMUTABLE SET search_path = pg_catalog, public AS $$
  SELECT CASE WHEN jsonb_typeof(md) = 'object' THEN md ELSE '{}'::jsonb END;
$$;

-- The owner of an identity with metadata_admin md: its owner_site, else the
-- hub, else NULL.
CREATE OR REPLACE FUNCTION goat_identity_owner(md jsonb) RETURNS text
LANGUAGE sql STABLE SET search_path = pg_catalog, public AS $$
  SELECT coalesce(nullif(md ->> 'owner_site', ''), goat_hub_name());
$$;

-- This site's name as an owner_site holds it: its node name here, without
-- the _<database> suffix ory-narrow-repset adds.
CREATE OR REPLACE FUNCTION goat_this_site() RETURNS text
LANGUAGE sql STABLE SET search_path = pg_catalog, public AS $$
  SELECT CASE WHEN right(me, length(current_database()) + 1) = '_' || current_database()
              THEN left(me, length(me) - length(current_database()) - 1)
              ELSE me END
    FROM (SELECT goat_local_node() AS me) s;
$$;

CREATE OR REPLACE FUNCTION goat_owner_refusal(p_identity uuid, p_owner text, p_what text) RETURNS void
LANGUAGE plpgsql SET search_path = pg_catalog, public AS $$
BEGIN
  IF p_owner IS NULL THEN
    RAISE EXCEPTION 'identity % has no owner_site and goat_hub_site names no hub at %; set goatnet_hub_site and run the ory-narrow-repset role', p_identity, goat_local_node()
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  RAISE EXCEPTION 'identity % is owned by %: % is refused at %; make it at %, or from the hub by a directive (ADR 1205 D6)',
    p_identity, p_owner, p_what, goat_local_node(), p_owner
    USING ERRCODE = 'insufficient_privilege';
END $$;

-- Refuses, naming the owner, unless this site owns the identity (or has no
-- Spock node). goat_identity_resave (revocation-guard/kratos.sql) calls it:
-- a resave re-issues the whole identity, so only its owner may make one.
CREATE OR REPLACE FUNCTION goat_owner_assert(p_identity uuid, p_what text) RETURNS void
LANGUAGE plpgsql SET search_path = pg_catalog, public AS $$
DECLARE
  owner text;
BEGIN
  IF goat_local_node() IS NULL THEN
    RETURN;
  END IF;
  SELECT goat_identity_owner(goat_meta_object(metadata_admin::jsonb)) INTO owner
    FROM public.identities WHERE id = p_identity;
  IF NOT FOUND THEN
    RETURN;  -- not here: the caller reports it
  END IF;
  IF owner IS NULL OR NOT goat_is_this_node(owner) THEN
    PERFORM goat_owner_refusal(p_identity, owner, p_what);
  END IF;
END $$;

DO $$
BEGIN
  IF (SELECT count(*) FROM pg_attribute WHERE attrelid = 'public.identities'::regclass AND NOT attisdropped
         AND attname IN ('traits', 'metadata_public', 'metadata_admin')) < 3 THEN
    RETURN;
  END IF;

  CREATE OR REPLACE FUNCTION goat_owner_stamp() RETURNS trigger
  LANGUAGE plpgsql SET search_path = pg_catalog, public AS $f$
  BEGIN
    IF goat_local_node() IS NULL THEN
      RETURN NEW;  -- no Spock node here: a goatnet of one site
    END IF;
    NEW.metadata_admin := goat_meta_object(NEW.metadata_admin::jsonb)
                          || jsonb_build_object('owner_site', goat_this_site());
    RETURN NEW;
  END $f$;
  DROP TRIGGER IF EXISTS goat_owner_stamp ON public.identities;
  CREATE TRIGGER goat_owner_stamp BEFORE INSERT ON public.identities
    FOR EACH ROW EXECUTE FUNCTION goat_owner_stamp();

  CREATE OR REPLACE FUNCTION goat_owner_only() RETURNS trigger
  LANGUAGE plpgsql SET search_path = pg_catalog, public AS $f$
  DECLARE
    owner  text;
    op     jsonb := goat_meta_object(OLD.metadata_public::jsonb);
    np     jsonb := goat_meta_object(NEW.metadata_public::jsonb);
    oa     jsonb := goat_meta_object(OLD.metadata_admin::jsonb);
    na     jsonb := goat_meta_object(NEW.metadata_admin::jsonb);
    os     text  := nullif(oa ->> 'owner_site', '');
    ns     text  := nullif(na ->> 'owner_site', '');
    og     jsonb;
    ng     jsonb;
  BEGIN
    IF goat_local_node() IS NULL THEN
      RETURN NEW;  -- no Spock node here: a goatnet of one site
    END IF;
    owner := goat_identity_owner(oa);
    IF owner IS NOT NULL AND goat_is_this_node(owner) THEN
      -- owner_site and owner_epoch move only inside goat_transfer_owner,
      -- which runs as the NOLOGIN role goat_owner_transfer.
      IF current_user <> 'goat_owner_transfer' THEN
        IF NOT na ? 'owner_epoch' THEN
          IF oa ? 'owner_epoch' THEN
            na := na || jsonb_build_object('owner_epoch', oa -> 'owner_epoch');  -- dropped: kept
            NEW.metadata_admin := na;
          END IF;
        ELSIF (na -> 'owner_epoch') IS DISTINCT FROM (oa -> 'owner_epoch') THEN
          PERFORM goat_owner_refusal(OLD.id, owner, 'changing owner_epoch');
        END IF;
      END IF;
      IF ns IS NULL THEN
        IF os IS NOT NULL THEN
          NEW.metadata_admin := na || jsonb_build_object('owner_site', os);  -- dropped: kept
        END IF;
      ELSIF ns IS DISTINCT FROM owner AND current_user <> 'goat_owner_transfer' THEN
        PERFORM goat_owner_refusal(OLD.id, owner, format('moving owner_site to %s', ns));
      END IF;
      RETURN NEW;
    END IF;
    IF OLD.traits::jsonb IS DISTINCT FROM NEW.traits::jsonb THEN
      PERFORM goat_owner_refusal(OLD.id, owner, 'a change of traits');
    END IF;
    IF oa IS DISTINCT FROM na THEN
      PERFORM goat_owner_refusal(OLD.id, owner, 'a change of metadata_admin');
    END IF;
    IF (op - 'groups') IS DISTINCT FROM (np - 'groups') THEN
      PERFORM goat_owner_refusal(OLD.id, owner, 'a change of metadata_public');
    END IF;
    IF (op -> 'groups') IS NOT DISTINCT FROM (np -> 'groups') THEN
      RETURN NEW;  -- no change the owner alone may make
    END IF;
    IF coalesce(jsonb_typeof(op -> 'groups'), 'array') <> 'array'
       OR coalesce(jsonb_typeof(np -> 'groups'), 'array') <> 'array' THEN
      PERFORM goat_owner_refusal(OLD.id, owner, 'a change of metadata_public');
    END IF;
    og := coalesce(op -> 'groups', '[]'::jsonb);
    ng := coalesce(np -> 'groups', '[]'::jsonb);
    IF EXISTS (SELECT 1 FROM jsonb_array_elements(og || ng) e WHERE jsonb_typeof(e) <> 'string') THEN
      PERFORM goat_owner_refusal(OLD.id, owner, 'a change of metadata_public');  -- @> would match inside an element
    END IF;
    IF og @> ng THEN
      RETURN NEW;  -- groups removed, or none changed: a revocation
    END IF;
    IF goat_is_hub_node(goat_local_node())
       AND (og - 'PLATFORM-ADMIN') @> (ng - 'PLATFORM-ADMIN') THEN
      RETURN NEW;  -- the hub granting PLATFORM-ADMIN (D10)
    END IF;
    PERFORM goat_owner_refusal(OLD.id, owner, 'adding a group');
    RETURN NULL;
  END $f$;
  DROP TRIGGER IF EXISTS goat_owner_only ON public.identities;
  CREATE TRIGGER goat_owner_only BEFORE UPDATE ON public.identities
    FOR EACH ROW EXECUTE FUNCTION goat_owner_only();

  -- D5: move an identity to another owner. Called by spock-hub-directives at
  -- the current owner to carry out the hub's transfer_owner directive; at any
  -- other site goat_owner_only refuses it as a change of metadata_admin. It
  -- runs as goat_owner_transfer, a role no one logs in as, and only that role
  -- may move owner_site or owner_epoch; EXECUTE is the installer's alone.
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'goat_owner_transfer') THEN
    CREATE ROLE goat_owner_transfer NOLOGIN;
  END IF;
  GRANT USAGE ON SCHEMA public TO goat_owner_transfer;
  GRANT SELECT, UPDATE ON public.identities TO goat_owner_transfer;
  -- The revocation guard's identities triggers run as the current user and
  -- read goat_revocations; ory-narrow-repset installs this file after it.
  IF to_regclass('public.goat_revocations') IS NOT NULL THEN
    GRANT SELECT ON public.goat_revocations TO goat_owner_transfer;
  END IF;
  CREATE OR REPLACE FUNCTION goat_transfer_owner(p_identity uuid, p_site text) RETURNS void
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $f$
  BEGIN
    IF nullif(p_site, '') IS NULL THEN
      RAISE EXCEPTION 'goat_transfer_owner: identity %: no site to transfer it to', p_identity
        USING ERRCODE = 'invalid_parameter_value';
    END IF;
    UPDATE public.identities
       SET metadata_admin = goat_meta_object(metadata_admin::jsonb)
                            || jsonb_build_object('owner_site', p_site,
                                                  'owner_epoch', goat_owner_epoch(metadata_admin::jsonb) + 1)
     WHERE id = p_identity;
    IF NOT FOUND THEN
      RAISE EXCEPTION 'goat_transfer_owner: identity % is not here', p_identity
        USING ERRCODE = 'no_data_found';
    END IF;
  END $f$;
  ALTER FUNCTION goat_transfer_owner(uuid, text) OWNER TO goat_owner_transfer;
  REVOKE ALL ON FUNCTION goat_transfer_owner(uuid, text) FROM PUBLIC;
END $$;

DO $$
BEGIN
  IF to_regclass('public.identity_credentials') IS NULL
     OR NOT EXISTS (SELECT 1 FROM pg_attribute WHERE attrelid = 'public.identities'::regclass
                      AND attname = 'metadata_admin' AND NOT attisdropped) THEN
    RETURN;
  END IF;
  CREATE OR REPLACE FUNCTION goat_owner_creds() RETURNS trigger
  LANGUAGE plpgsql SET search_path = pg_catalog, public AS $f$
  DECLARE
    md    jsonb;
    owner text;
  BEGIN
    IF goat_local_node() IS NULL THEN
      RETURN NULL;
    END IF;
    SELECT metadata_admin::jsonb INTO md FROM public.identities WHERE id = OLD.identity_id;
    IF NOT FOUND THEN
      RETURN NULL;  -- the identity is gone: a deletion, which any site may make
    END IF;
    owner := goat_identity_owner(md);
    IF owner IS NOT NULL AND goat_is_this_node(owner) THEN
      RETURN NULL;
    END IF;
    IF EXISTS (SELECT 1 FROM public.identity_credentials
                WHERE identity_id = OLD.identity_id
                  AND identity_credential_type_id = OLD.identity_credential_type_id) THEN
      RETURN NULL;  -- saved again with the same credential type
    END IF;
    PERFORM goat_owner_refusal(OLD.identity_id, owner, 'removing a credential');
    RETURN NULL;
  END $f$;
  DROP TRIGGER IF EXISTS goat_owner_creds ON public.identity_credentials;
  CREATE CONSTRAINT TRIGGER goat_owner_creds AFTER DELETE ON public.identity_credentials
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION goat_owner_creds();
END $$;

-- ADR 1205 D6 at the receiving site. Kratos saves an identity by rewriting
-- its whole row and deleting and inserting every credential row, and Spock
-- keeps the last commit of a row. So a write a non-owner may make (a
-- password change, a group removal, a deactivation) carries that site's
-- copy of the fields only the owner changes, and could put an older copy
-- back over the owner's edit. Two ALWAYS triggers, which fire only inside
-- Spock's apply (goat_sending_node() is not NULL) for a row whose sending
-- node is not the identity's owner as this site holds it:
--
--   goat_owner_receive        BEFORE UPDATE on identities (a row from the
--                             owner whose owner_epoch is below this site's
--                             was written before its sender owned the
--                             identity, and is treated as not from the
--                             owner): keeps this site's
--                             traits, metadata_admin and metadata_public
--                             other than its groups; takes the groups, the
--                             state and every other column as received.
--   goat_owner_receive_creds  BEFORE INSERT on identity_credentials: drops a
--                             credential of a type the identity did not hold
--                             here when the transaction began (a second
--                             factor its owner reset, saved again by the
--                             other site), and the identifiers of a dropped
--                             credential. A type held here is taken.
--
-- A row from the owner, or from any site while the owner is this site's
-- own unknown (no owner_site and no hub named), is taken as received.
-- 'unknown' as the sending node, or a subscription that forwards origins
-- (ADR 1205 D9), is not the owner.

-- How many times the identity has been transferred (goat_transfer_owner),
-- 0 when never. A row whose owner_epoch is below this site's was written
-- before its sender knew of the latest transfer.
CREATE OR REPLACE FUNCTION goat_owner_epoch(md jsonb) RETURNS bigint
LANGUAGE sql IMMUTABLE SET search_path = pg_catalog, public AS $$
  SELECT CASE WHEN jsonb_typeof(goat_meta_object(md) -> 'owner_epoch') = 'number'
              THEN (goat_meta_object(md) ->> 'owner_epoch')::numeric::bigint ELSE 0 END;
$$;

-- True when a replicated row sent by node is the owner's: node is the
-- owner as this site's copy (old_md) names it, and the row's owner_epoch is
-- not below this site's. True for any sender while the owner is unknown here
-- (no owner_site, no hub named); false while a subscription forwards origins.
CREATE OR REPLACE FUNCTION goat_row_from_owner(node text, old_md jsonb, new_md jsonb) RETURNS boolean
LANGUAGE sql STABLE SET search_path = pg_catalog, public AS $$
  SELECT CASE WHEN goat_identity_owner(goat_meta_object(old_md)) IS NULL THEN true
              WHEN goat_forwards_origins() THEN false
              ELSE goat_node_is_site(node, goat_identity_owner(goat_meta_object(old_md)))
                   AND goat_owner_epoch(new_md) >= goat_owner_epoch(old_md) END;
$$;

DO $$
BEGIN
  IF (SELECT count(*) FROM pg_attribute WHERE attrelid = 'public.identities'::regclass AND NOT attisdropped
         AND attname IN ('traits', 'metadata_public', 'metadata_admin')) < 3 THEN
    RETURN;
  END IF;
  CREATE OR REPLACE FUNCTION goat_owner_receive() RETURNS trigger
  LANGUAGE plpgsql SET search_path = pg_catalog, public AS $f$
  DECLARE
    op jsonb := goat_meta_object(OLD.metadata_public::jsonb);
    np jsonb := goat_meta_object(NEW.metadata_public::jsonb);
  BEGIN
    IF goat_sending_node() IS NULL OR goat_local_node() IS NULL
       OR goat_row_from_owner(goat_sending_node(), OLD.metadata_admin::jsonb, NEW.metadata_admin::jsonb) THEN
      RETURN NEW;
    END IF;
    NEW.traits := OLD.traits;
    NEW.metadata_admin := OLD.metadata_admin;
    IF (op - 'groups') IS DISTINCT FROM (np - 'groups') THEN
      NEW.metadata_public := (op - 'groups')
        || CASE WHEN np ? 'groups' THEN jsonb_build_object('groups', np -> 'groups') ELSE '{}'::jsonb END;
    END IF;
    RETURN NEW;
  END $f$;
  DROP TRIGGER IF EXISTS goat_owner_receive ON public.identities;
  CREATE TRIGGER goat_owner_receive BEFORE UPDATE ON public.identities
    FOR EACH ROW EXECUTE FUNCTION goat_owner_receive();
  ALTER TABLE public.identities ENABLE ALWAYS TRIGGER goat_owner_receive;
END $$;

DO $$
BEGIN
  IF to_regclass('public.identity_credentials') IS NULL
     OR NOT EXISTS (SELECT 1 FROM pg_attribute WHERE attrelid = 'public.identities'::regclass
                      AND attname = 'metadata_admin' AND NOT attisdropped) THEN
    RETURN;
  END IF;
  -- The credential types an identity held before this transaction deleted
  -- them, kept for the transaction in goat.creds_held as ' <identity>:<type>'.
  CREATE OR REPLACE FUNCTION goat_owner_receive_held() RETURNS trigger
  LANGUAGE plpgsql SET search_path = pg_catalog, public AS $f$
  BEGIN
    IF goat_sending_node() IS NOT NULL THEN
      PERFORM set_config('goat.creds_held',
        coalesce(current_setting('goat.creds_held', true), '') || ' ' || OLD.identity_id || ':' || OLD.identity_credential_type_id, true);
    END IF;
    RETURN OLD;
  END $f$;
  DROP TRIGGER IF EXISTS goat_owner_receive_held ON public.identity_credentials;
  CREATE TRIGGER goat_owner_receive_held BEFORE DELETE ON public.identity_credentials
    FOR EACH ROW EXECUTE FUNCTION goat_owner_receive_held();
  ALTER TABLE public.identity_credentials ENABLE ALWAYS TRIGGER goat_owner_receive_held;

  CREATE OR REPLACE FUNCTION goat_owner_receive_creds() RETURNS trigger
  LANGUAGE plpgsql SET search_path = pg_catalog, public AS $f$
  DECLARE
    md jsonb;
  BEGIN
    IF goat_sending_node() IS NULL OR goat_local_node() IS NULL THEN
      RETURN NEW;
    END IF;
    SELECT metadata_admin::jsonb INTO md FROM public.identities WHERE id = NEW.identity_id;
    IF NOT FOUND OR goat_row_from_owner(goat_sending_node(), md, md) THEN
      RETURN NEW;
    END IF;
    IF EXISTS (SELECT 1 FROM public.identity_credentials
                WHERE identity_id = NEW.identity_id
                  AND identity_credential_type_id = NEW.identity_credential_type_id)
       OR position(' ' || NEW.identity_id || ':' || NEW.identity_credential_type_id || ' '
                   IN coalesce(current_setting('goat.creds_held', true), '') || ' ') > 0 THEN
      RETURN NEW;
    END IF;
    PERFORM set_config('goat.creds_dropped',
      coalesce(current_setting('goat.creds_dropped', true), '') || ' ' || NEW.id, true);
    RETURN NULL;
  END $f$;
  DROP TRIGGER IF EXISTS goat_owner_receive_creds ON public.identity_credentials;
  CREATE TRIGGER goat_owner_receive_creds BEFORE INSERT ON public.identity_credentials
    FOR EACH ROW EXECUTE FUNCTION goat_owner_receive_creds();
  ALTER TABLE public.identity_credentials ENABLE ALWAYS TRIGGER goat_owner_receive_creds;

  IF to_regclass('public.identity_credential_identifiers') IS NOT NULL THEN
    CREATE OR REPLACE FUNCTION goat_owner_receive_idents() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, public AS $f$
    BEGIN
      IF goat_sending_node() IS NOT NULL
         AND position(' ' || NEW.identity_credential_id || ' '
                      IN coalesce(current_setting('goat.creds_dropped', true), '') || ' ') > 0 THEN
        RETURN NULL;  -- its credential was dropped above
      END IF;
      RETURN NEW;
    END $f$;
    DROP TRIGGER IF EXISTS goat_owner_receive_idents ON public.identity_credential_identifiers;
    CREATE TRIGGER goat_owner_receive_idents BEFORE INSERT ON public.identity_credential_identifiers
      FOR EACH ROW EXECUTE FUNCTION goat_owner_receive_idents();
    ALTER TABLE public.identity_credential_identifiers ENABLE ALWAYS TRIGGER goat_owner_receive_idents;
  END IF;
END $$;

-- ADR 1205 D6: an administrator signs a person in by a recovery code or link
-- only at the identity's owner. Kratos marks a code or token an
-- administrator issued (POST /admin/recovery/code, /admin/recovery/link)
-- code_type / token_type 1; the person's own recovery (2) is allowed at any
-- site. These tables are in no replication set (X13), so an ordinary
-- trigger at the issuing site is the whole check.
DO $$
BEGIN
  IF to_regclass('public.identity_recovery_codes') IS NOT NULL
     AND EXISTS (SELECT 1 FROM pg_attribute WHERE attrelid = to_regclass('public.identity_recovery_codes')
                   AND attname = 'code_type' AND NOT attisdropped) THEN
    CREATE OR REPLACE FUNCTION goat_owner_recovery_code() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, public AS $f$
    BEGIN
      IF NEW.code_type = 1 THEN
        PERFORM goat_owner_assert(NEW.identity_id, 'an admin-issued recovery code');
      END IF;
      RETURN NEW;
    END $f$;
    DROP TRIGGER IF EXISTS goat_owner_recovery_code ON public.identity_recovery_codes;
    CREATE TRIGGER goat_owner_recovery_code BEFORE INSERT ON public.identity_recovery_codes
      FOR EACH ROW EXECUTE FUNCTION goat_owner_recovery_code();
  END IF;
  IF to_regclass('public.identity_recovery_tokens') IS NOT NULL
     AND EXISTS (SELECT 1 FROM pg_attribute WHERE attrelid = to_regclass('public.identity_recovery_tokens')
                   AND attname = 'token_type' AND NOT attisdropped) THEN
    CREATE OR REPLACE FUNCTION goat_owner_recovery_token() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, public AS $f$
    BEGIN
      IF NEW.token_type = 1 AND NEW.identity_id IS NOT NULL THEN
        PERFORM goat_owner_assert(NEW.identity_id, 'an admin-issued recovery link');
      END IF;
      RETURN NEW;
    END $f$;
    DROP TRIGGER IF EXISTS goat_owner_recovery_token ON public.identity_recovery_tokens;
    CREATE TRIGGER goat_owner_recovery_token BEFORE INSERT ON public.identity_recovery_tokens
      FOR EACH ROW EXECUTE FUNCTION goat_owner_recovery_token();
  END IF;
END $$;
