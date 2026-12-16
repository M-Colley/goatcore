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
  -- A re-issue of a row this site held: goat_owner_reassert's own here, or
  -- a replicated transaction that deleted the identity, holding the group,
  -- before inserting it again. Neither is a grant.
  IF TG_OP = 'INSERT' THEN
    BEGIN
      IF public.goat_owner_txn_noted('reissue', NEW.id::text)
         OR coalesce(public.goat_owner_txn_get('stash', NEW.id::text) -> 'metadata_public' -> 'groups', '[]'::jsonb)
            ? 'PLATFORM-ADMIN' THEN
        RETURN NEW;
      END IF;
    EXCEPTION WHEN insufficient_privilege OR undefined_function OR undefined_table THEN
      NULL;  -- a login without the re-assert's functions: no re-issue
    END;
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
--                         the creating site owns it), and as created_site,
--                         the site that created it (ADR 1237 provenance,
--                         docs/design/phoenix-provenance.md §2). A re-issue
--                         re-inserts under replica role, so neither is
--                         stamped again: the copied row carries both.
--   goat_owner_only       BEFORE UPDATE: at every site, created_site never
--                         changes: an update that changes, drops or adds it
--                         gets the old value, or none, back. At the owner,
--                         owner_site moves only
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
                          || jsonb_build_object('owner_site', goat_this_site(),
                                                'created_site', goat_this_site());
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
    IF (na -> 'created_site') IS DISTINCT FROM (oa -> 'created_site') THEN
      -- created_site is written once, at insert; nothing moves it. An identity
      -- created before it was recorded keeps none: no value is guessed.
      IF oa ? 'created_site' THEN
        na := na || jsonb_build_object('created_site', oa -> 'created_site');
      ELSE
        na := na - 'created_site';
      END IF;
      NEW.metadata_admin := na;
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
-- before its sender knew of the latest transfer. A whole number of 0 or more:
-- a fraction reads as its floor, anything else as 0.
CREATE OR REPLACE FUNCTION goat_owner_epoch(md jsonb) RETURNS bigint
LANGUAGE sql IMMUTABLE SET search_path = pg_catalog, public AS $$
  SELECT CASE WHEN jsonb_typeof(goat_meta_object(md) -> 'owner_epoch') = 'number'
               AND (goat_meta_object(md) ->> 'owner_epoch')::numeric BETWEEN 0 AND 4611686018427387903
              THEN floor((goat_meta_object(md) ->> 'owner_epoch')::numeric)::bigint ELSE 0 END;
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
    IF (NEW.traits::jsonb IS DISTINCT FROM OLD.traits::jsonb
        OR goat_meta_object(NEW.metadata_admin::jsonb) IS DISTINCT FROM goat_meta_object(OLD.metadata_admin::jsonb)
        OR (op - 'groups') IS DISTINCT FROM (np - 'groups'))
    THEN
      PERFORM goat_owner_reassert_consider(NEW.id, 'fields', OLD.metadata_admin::jsonb, NEW.metadata_admin::jsonb);
    ELSIF coalesce(goat_is_this_node(goat_identity_owner(goat_meta_object(OLD.metadata_admin::jsonb))), false)
          AND (SELECT reissued FROM public.goat_owner_tries_hour(NEW.id)) THEN
      -- This site re-issued the identity in the last hour: the save may have
      -- crossed the re-issue at its sender, so the next re-issue carries it.
      PERFORM public.goat_owner_reassert_queue(NEW.id, 'fields', goat_owner_epoch(OLD.metadata_admin::jsonb), false);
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

-- The owner's re-assert after a partition heals (ADR 1205 D6,
-- island-mode-write-inventory.md section 11): its local state. These tables
-- are in no replication set (ory-narrow-repset lists them as excluded) and
-- belong to postgres, like every other object in the database. Only the
-- functions below, which run as goat_owner_receiver, a role no one logs in as,
-- write them; that role holds the table rights they need and nothing more. EXECUTE on each is the
-- installer's alone, except goat_owner_txn_add_used and goat_owner_txn_used,
-- which every save calls, Kratos's own included: they note and read the used
-- lookup codes of the caller's own transaction only, and a note can only mark
-- more codes used. A Kratos login keeps EXECUTE on those two.
--
--   goat_owner_txn             what a transaction noted, a replicated one
--                              while it was applied here, or any save of a
--                              lookup_secret row with used codes; tagged with
--                              its id, read by that transaction only and
--                              cleared at its commit
--   goat_owner_reassert_due    one row per identity this site re-issues
--   goat_owner_reassert_tries  each re-issue attempt, for the cap of 3 an hour
--   goat_owner_reship_short    a re-issue received here that left the
--                              identity without its password (or another
--                              first factor) or a credential without its
--                              identifier, which it had here
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'goat_owner_receiver') THEN
    CREATE ROLE goat_owner_receiver NOLOGIN;
  END IF;
END $$;
GRANT USAGE ON SCHEMA public TO goat_owner_receiver;

CREATE TABLE IF NOT EXISTS public.goat_owner_txn (
  xact xid8 NOT NULL,
  kind text NOT NULL CHECK (kind IN ('held', 'dropped', 'stash', 'aside', 'reissue', 'used')),
  ref  text NOT NULL,
  md   jsonb,
  PRIMARY KEY (xact, kind, ref)
);
CREATE TABLE IF NOT EXISTS public.goat_owner_reassert_due (
  identity_id  uuid        PRIMARY KEY,
  reason       text        NOT NULL CHECK (reason IN ('fields', 'credentials')),
  row_epoch    bigint      NOT NULL DEFAULT 0 CHECK (row_epoch >= 0),
  former_owner boolean     NOT NULL DEFAULT false,
  first_seen   timestamptz NOT NULL DEFAULT clock_timestamp(),
  attempts     integer     NOT NULL DEFAULT 0,
  last_at      timestamptz
);
CREATE TABLE IF NOT EXISTS public.goat_owner_reassert_tries (
  identity_id uuid        NOT NULL,
  at          timestamptz NOT NULL DEFAULT clock_timestamp(),
  ok          boolean     NOT NULL
);
CREATE TABLE IF NOT EXISTS public.goat_owner_reship_short (
  identity_id uuid        NOT NULL,
  cred_type   text        NOT NULL,
  reason      text        NOT NULL,
  sender      text,
  at          timestamptz NOT NULL DEFAULT clock_timestamp()
);
ALTER TABLE public.goat_owner_reship_short DROP CONSTRAINT IF EXISTS goat_owner_reship_short_reason_check;
ALTER TABLE public.goat_owner_reship_short ADD CONSTRAINT goat_owner_reship_short_reason_check
  CHECK (reason IN ('type_gone', 'identifier_gone', 'address_gone'));
ALTER TABLE public.goat_owner_txn            OWNER TO CURRENT_USER;
ALTER TABLE public.goat_owner_reassert_due   OWNER TO CURRENT_USER;
ALTER TABLE public.goat_owner_reassert_tries OWNER TO CURRENT_USER;
ALTER TABLE public.goat_owner_reship_short   OWNER TO CURRENT_USER;
REVOKE ALL ON public.goat_owner_txn, public.goat_owner_reassert_due,
              public.goat_owner_reassert_tries, public.goat_owner_reship_short FROM PUBLIC;
REVOKE ALL ON public.goat_owner_txn, public.goat_owner_reassert_due,
              public.goat_owner_reassert_tries, public.goat_owner_reship_short FROM goat_owner_receiver;
GRANT SELECT, INSERT, UPDATE, DELETE ON public.goat_owner_txn          TO goat_owner_receiver;
GRANT SELECT, INSERT, UPDATE, DELETE ON public.goat_owner_reassert_due TO goat_owner_receiver;
GRANT SELECT, INSERT, DELETE ON public.goat_owner_reassert_tries       TO goat_owner_receiver;
GRANT SELECT, INSERT, DELETE ON public.goat_owner_reship_short         TO goat_owner_receiver;

-- A row of goat_owner_txn is written by the transaction it names, and no
-- other.
CREATE OR REPLACE FUNCTION goat_owner_txn_tag() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public AS $$
BEGIN
  IF NEW.xact IS DISTINCT FROM pg_current_xact_id() THEN
    RAISE EXCEPTION 'goat_owner_txn: a row is written by its own transaction only'
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS goat_owner_txn_tag ON public.goat_owner_txn;
CREATE TRIGGER goat_owner_txn_tag BEFORE INSERT OR UPDATE ON public.goat_owner_txn
  FOR EACH ROW EXECUTE FUNCTION goat_owner_txn_tag();
ALTER TABLE public.goat_owner_txn ENABLE ALWAYS TRIGGER goat_owner_txn_tag;

-- A transaction's rows go at its commit, except those of kind aside, which
-- goat_owner_reship_check reads at commit and removes.
CREATE OR REPLACE FUNCTION goat_owner_txn_clear() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
BEGIN
  DELETE FROM public.goat_owner_txn WHERE xact = pg_current_xact_id() AND kind <> 'aside';
  RETURN NULL;
END $$;
ALTER FUNCTION goat_owner_txn_clear() OWNER TO goat_owner_receiver;
REVOKE ALL ON FUNCTION goat_owner_txn_clear() FROM PUBLIC;
DROP TRIGGER IF EXISTS goat_owner_txn_clear ON public.goat_owner_txn;
CREATE CONSTRAINT TRIGGER goat_owner_txn_clear AFTER INSERT ON public.goat_owner_txn
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION goat_owner_txn_clear();
ALTER TABLE public.goat_owner_txn ENABLE ALWAYS TRIGGER goat_owner_txn_clear;

-- True when x is this transaction's id or one of its subtransactions': the
-- only transactions in progress whose rows this one sees.
CREATE OR REPLACE FUNCTION goat_owner_txn_mine(x xid) RETURNS boolean
LANGUAGE plpgsql VOLATILE SET search_path = pg_catalog, public AS $$
DECLARE
  -- x as the 64-bit id nearest this transaction's: live ids lie within 2^31
  -- of each other.
  cur  bigint := pg_current_xact_id()::text::bigint;
  d    bigint := ((x::text::bigint - (cur & 4294967295)) % 4294967296 + 4294967296) % 4294967296;
  id8  bigint;
BEGIN
  IF d >= 2147483648 THEN
    d := d - 4294967296;
  END IF;
  id8 := cur + d;
  IF id8 < 3 THEN
    RETURN false;
  END IF;
  RETURN coalesce(pg_xact_status(id8::text::xid8) = 'in progress', false);
EXCEPTION WHEN others THEN
  RETURN false;
END $$;

CREATE OR REPLACE FUNCTION goat_owner_txn_note(p_kind text, p_ref text, p_md jsonb DEFAULT NULL) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
BEGIN
  IF p_kind = 'reissue' THEN
    RAISE EXCEPTION 'goat_owner_txn_note: a re-issue is marked by goat_owner_reassert only'
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  INSERT INTO public.goat_owner_txn (xact, kind, ref, md) VALUES (pg_current_xact_id(), p_kind, p_ref, p_md)
  ON CONFLICT (xact, kind, ref) DO NOTHING;
END $$;

-- goat_owner_reassert's mark that this transaction re-issues the identity
-- it stores: the platform-admin ceiling takes the re-inserted row as held.
CREATE OR REPLACE FUNCTION goat_owner_txn_mark_reissue(p_identity uuid) RETURNS void
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
  INSERT INTO public.goat_owner_txn (xact, kind, ref) VALUES (pg_current_xact_id(), 'reissue', p_identity::text)
  ON CONFLICT (xact, kind, ref) DO NOTHING;
$$;

-- What this transaction noted: md ('{}' when it noted none), or NULL.
CREATE OR REPLACE FUNCTION goat_owner_txn_get(p_kind text, p_ref text) RETURNS jsonb
LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, public AS $$
  SELECT coalesce(md, '{}'::jsonb) FROM public.goat_owner_txn
   WHERE xact = pg_current_xact_id() AND kind = p_kind AND ref = p_ref AND goat_owner_txn_mine(xmin)
   LIMIT 1;
$$;

CREATE OR REPLACE FUNCTION goat_owner_txn_noted(p_kind text, p_ref text) RETURNS boolean
LANGUAGE sql VOLATILE SET search_path = pg_catalog, public AS $$
  SELECT public.goat_owner_txn_get(p_kind, p_ref) IS NOT NULL;
$$;

-- The credential types (and, as @<table>, the address tables) this site held
-- of an identity when a re-issue received in this transaction dropped them,
-- with their identifier (or address) count.
CREATE OR REPLACE FUNCTION goat_owner_txn_aside(p_identity uuid)
RETURNS TABLE (cred_type text, idents integer, sender text)
LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, public AS $$
  SELECT split_part(ref, ':', 2), (md ->> 'idents')::integer, md ->> 'sender' FROM public.goat_owner_txn
   WHERE xact = pg_current_xact_id() AND kind = 'aside' AND ref LIKE p_identity::text || ':%' AND goat_owner_txn_mine(xmin);
$$;

CREATE OR REPLACE FUNCTION goat_owner_txn_forget_aside(p_identity uuid) RETURNS void
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
  DELETE FROM public.goat_owner_txn
   WHERE xact = pg_current_xact_id() AND kind = 'aside' AND ref LIKE p_identity::text || ':%';
$$;

-- The lookup codes a lookup_secret row of the identity held used here when
-- this transaction deleted it, added to what the transaction noted before.
CREATE OR REPLACE FUNCTION goat_owner_txn_add_used(p_identity uuid, p_type text, p_codes jsonb) RETURNS void
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
  INSERT INTO public.goat_owner_txn AS t (xact, kind, ref, md)
  VALUES (pg_current_xact_id(), 'used', p_identity || ':' || p_type, jsonb_build_object('used', p_codes))
  ON CONFLICT (xact, kind, ref) DO UPDATE SET md = jsonb_build_object('used', (t.md -> 'used') || (excluded.md -> 'used'));
$$;

-- What this transaction noted as used for the identity's credential type,
-- or NULL. Any login may read it: it is this transaction's own note, and it
-- only ever marks more codes used.
CREATE OR REPLACE FUNCTION goat_owner_txn_used(p_identity uuid, p_type text) RETURNS jsonb
LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, public AS $$
  SELECT md -> 'used' FROM public.goat_owner_txn
   WHERE xact = pg_current_xact_id() AND kind = 'used' AND ref = p_identity || ':' || p_type AND goat_owner_txn_mine(xmin)
   LIMIT 1;
$$;

CREATE OR REPLACE FUNCTION goat_owner_reship_short_note(p_identity uuid, p_type text, p_reason text, p_sender text) RETURNS void
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
  INSERT INTO public.goat_owner_reship_short (identity_id, cred_type, reason, sender)
  VALUES (p_identity, p_type, p_reason, p_sender);
  DELETE FROM public.goat_owner_reship_short WHERE at < clock_timestamp() - interval '30 days';
$$;

-- A lookup code is used when it carries a used_at that is not Go's zero time.
CREATE OR REPLACE FUNCTION goat_code_used(c jsonb) RETURNS boolean
LANGUAGE sql IMMUTABLE SET search_path = pg_catalog, public AS $$
  SELECT jsonb_typeof(c -> 'used_at') = 'string' AND c ->> 'used_at' NOT LIKE '0001-01-01%';
$$;

-- cfg with each recovery code that used (an array of codes) marks used
-- marked used; cfg unchanged when it holds no recovery codes.
CREATE OR REPLACE FUNCTION goat_config_with_used(cfg jsonb, used jsonb) RETURNS jsonb
LANGUAGE sql IMMUTABLE SET search_path = pg_catalog, public AS $$
  SELECT CASE WHEN jsonb_typeof(cfg -> 'recovery_codes') <> 'array' OR jsonb_typeof(used) <> 'array' THEN cfg
    ELSE jsonb_set(cfg, '{recovery_codes}', coalesce((
      SELECT jsonb_agg(CASE WHEN public.goat_code_used(e) THEN e
                            ELSE coalesce((SELECT e || jsonb_build_object('used_at', r -> 'used_at')
                                             FROM jsonb_array_elements(used) r
                                            WHERE r ->> 'code' = e ->> 'code' AND public.goat_code_used(r) LIMIT 1), e) END
                       ORDER BY o)
        FROM jsonb_array_elements(cfg -> 'recovery_codes') WITH ORDINALITY AS x(e, o)), '[]'::jsonb)) END;
$$;

-- Marks used, in this site's lookup_secret rows of the identity, each code
-- that p_config marks used. p_type is the credential type id as text.
DROP FUNCTION IF EXISTS goat_owner_merge_used_codes(uuid, anyelement, jsonb);
CREATE OR REPLACE FUNCTION goat_owner_merge_used_codes(p_identity uuid, p_type text, p_config jsonb) RETURNS void
LANGUAGE plpgsql SET search_path = pg_catalog, public AS $$
BEGIN
  IF p_config IS NULL OR jsonb_typeof(p_config -> 'recovery_codes') <> 'array'
     OR to_regclass('public.identity_credential_types') IS NULL
     OR NOT EXISTS (SELECT 1 FROM public.identity_credential_types
                     WHERE id::text = p_type AND name = 'lookup_secret') THEN
    RETURN;
  END IF;
  UPDATE public.identity_credentials c
     SET config = (SELECT jsonb_set(c.config::jsonb, '{recovery_codes}',
                     coalesce(jsonb_agg(
                       CASE WHEN public.goat_code_used(e) THEN e
                            ELSE coalesce((SELECT e || jsonb_build_object('used_at', r -> 'used_at')
                                             FROM jsonb_array_elements(p_config -> 'recovery_codes') r
                                            WHERE r ->> 'code' = e ->> 'code' AND public.goat_code_used(r) LIMIT 1), e) END
                       ORDER BY o), '[]'::jsonb))::json
                     FROM jsonb_array_elements(c.config::jsonb -> 'recovery_codes') WITH ORDINALITY AS x(e, o))
   WHERE c.identity_id = p_identity AND c.identity_credential_type_id::text = p_type
     AND jsonb_typeof(c.config::jsonb -> 'recovery_codes') = 'array';
END $$;

-- True when this site may re-issue an identity whose stored metadata_admin
-- is stored, against a received row row_md (NULL when no identities row was
-- received): it is the owner, or the row names this site as owner at a lower
-- owner_epoch than this site holds (the former owner, after a transfer the
-- row's sender had not seen). Read from the stored row only.
CREATE OR REPLACE FUNCTION goat_reassert_side(stored jsonb, row_md jsonb) RETURNS boolean
LANGUAGE sql STABLE SET search_path = pg_catalog, public AS $$
  SELECT coalesce(goat_is_this_node(goat_identity_owner(goat_meta_object(stored))), false)
      OR (row_md IS NOT NULL
          AND coalesce(goat_is_this_node(goat_identity_owner(goat_meta_object(row_md))), false)
          AND goat_owner_epoch(stored) > goat_owner_epoch(row_md));
$$;

CREATE OR REPLACE FUNCTION goat_owner_reassert_queue(p_identity uuid, p_reason text, p_row_epoch bigint, p_former boolean) RETURNS void
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
  INSERT INTO public.goat_owner_reassert_due (identity_id, reason, row_epoch, former_owner)
  VALUES (p_identity, p_reason, greatest(p_row_epoch, 0), p_former)
  ON CONFLICT (identity_id) DO UPDATE
    SET row_epoch    = least(goat_owner_reassert_due.row_epoch, EXCLUDED.row_epoch),
        former_owner = goat_owner_reassert_due.former_owner OR EXCLUDED.former_owner;
$$;

-- Queues the identity when this site may re-issue it (goat_reassert_side).
CREATE OR REPLACE FUNCTION goat_owner_reassert_consider(p_identity uuid, p_reason text, p_stored jsonb, p_row jsonb) RETURNS void
LANGUAGE plpgsql SET search_path = pg_catalog, public AS $$
BEGIN
  IF goat_reassert_side(p_stored, p_row) THEN
    PERFORM public.goat_owner_reassert_queue(p_identity, p_reason,
      CASE WHEN p_row IS NULL THEN goat_owner_epoch(p_stored) ELSE goat_owner_epoch(p_row) END,
      NOT coalesce(goat_is_this_node(goat_identity_owner(goat_meta_object(p_stored))), false));
  END IF;
END $$;

-- The queue entry, locked, or no row.
CREATE OR REPLACE FUNCTION goat_owner_due(p_identity uuid) RETURNS SETOF public.goat_owner_reassert_due
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
  SELECT * FROM public.goat_owner_reassert_due WHERE identity_id = p_identity FOR UPDATE;
$$;

-- Ends an attempt: drop (the entry goes), ok (the entry goes, a success is
-- counted) or failed (the entry stays, the attempt is counted).
CREATE OR REPLACE FUNCTION goat_owner_due_end(p_identity uuid, p_outcome text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
BEGIN
  IF p_outcome IN ('drop', 'ok') THEN
    DELETE FROM public.goat_owner_reassert_due WHERE identity_id = p_identity;
  ELSE
    UPDATE public.goat_owner_reassert_due SET attempts = attempts + 1, last_at = clock_timestamp()
     WHERE identity_id = p_identity;
  END IF;
  IF p_outcome IN ('ok', 'failed') THEN
    INSERT INTO public.goat_owner_reassert_tries (identity_id, ok) VALUES (p_identity, p_outcome = 'ok');
    DELETE FROM public.goat_owner_reassert_tries WHERE at < clock_timestamp() - interval '1 day';
  END IF;
END $$;

-- Attempts on the identity in the last hour, and whether one re-issued it.
CREATE OR REPLACE FUNCTION goat_owner_tries_hour(p_identity uuid, OUT tries bigint, OUT reissued boolean)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public AS $$
  SELECT count(*), coalesce(bool_or(ok), false) FROM public.goat_owner_reassert_tries
   WHERE identity_id = p_identity AND at > clock_timestamp() - interval '1 hour';
$$;

-- The queue, oldest first, for spock-hub-directives.
CREATE OR REPLACE FUNCTION goat_owner_reassert_list() RETURNS TABLE (identity_id uuid, reason text, attempts integer)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public AS $$
  SELECT identity_id, reason, attempts FROM public.goat_owner_reassert_due ORDER BY first_seen;
$$;

-- The counts spock-hub-directives exports: queued; queued and at the cap
-- (3 attempts in the last hour); queued with a failed attempt; and re-issues
-- received here in the last day that left an identity short.
CREATE OR REPLACE FUNCTION goat_owner_reassert_counts(OUT pending bigint, OUT capped bigint, OUT failing bigint, OUT short bigint)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public AS $$
  SELECT (SELECT count(*) FROM public.goat_owner_reassert_due),
         (SELECT count(*) FROM public.goat_owner_reassert_due d
           WHERE (SELECT count(*) FROM public.goat_owner_reassert_tries x
                   WHERE x.identity_id = d.identity_id AND x.at > clock_timestamp() - interval '1 hour') >= 3),
         (SELECT count(*) FROM public.goat_owner_reassert_due WHERE attempts > 0),
         (SELECT count(*) FROM public.goat_owner_reship_short WHERE at > clock_timestamp() - interval '1 day');
$$;

DO $$
DECLARE
  f text;
BEGIN
  FOREACH f IN ARRAY ARRAY['goat_owner_txn_note(text,text,jsonb)', 'goat_owner_txn_mark_reissue(uuid)',
                           'goat_owner_txn_get(text,text)', 'goat_owner_txn_aside(uuid)', 'goat_owner_txn_forget_aside(uuid)',
                           'goat_owner_reship_short_note(uuid,text,text,text)', 'goat_owner_reassert_queue(uuid,text,bigint,boolean)',
                           'goat_owner_due(uuid)', 'goat_owner_due_end(uuid,text)', 'goat_owner_tries_hour(uuid)',
                           'goat_owner_reassert_list()', 'goat_owner_reassert_counts()'] LOOP
    EXECUTE format('ALTER FUNCTION %s OWNER TO goat_owner_receiver', f);
    EXECUTE format('REVOKE ALL ON FUNCTION %s FROM PUBLIC', f);
  END LOOP;
END $$;
-- Called by the credential triggers on every save, Kratos's own included: a
-- note of used codes, in and for the caller's own transaction only.
ALTER FUNCTION goat_owner_txn_add_used(uuid,text,jsonb) OWNER TO goat_owner_receiver;
ALTER FUNCTION goat_owner_txn_used(uuid,text) OWNER TO goat_owner_receiver;
GRANT EXECUTE ON FUNCTION goat_owner_txn_add_used(uuid,text,jsonb), goat_owner_txn_used(uuid,text) TO PUBLIC;

DO $$
BEGIN
  IF to_regclass('public.identity_credentials') IS NULL
     OR NOT EXISTS (SELECT 1 FROM pg_attribute WHERE attrelid = 'public.identities'::regclass
                      AND attname = 'metadata_admin' AND NOT attisdropped) THEN
    RETURN;
  END IF;
  -- The credential types an identity held before this transaction deleted
  -- them, noted in goat_owner_txn for this transaction only.
  --
  -- At the owner, another site's save of an identity this site re-issued in
  -- the last hour queues it again: the save may have crossed the re-issue,
  -- and a second re-issue carries the save's result to that site.
  CREATE OR REPLACE FUNCTION goat_owner_receive_held() RETURNS trigger
  LANGUAGE plpgsql SET search_path = pg_catalog, public AS $f$
  DECLARE
    md jsonb;
  BEGIN
    -- A lookup code used here stays used: whichever row of the type the
    -- transaction inserts next carries the mark (goat_owner_receive_creds),
    -- in a received transaction and in a save made here alike.
    IF jsonb_typeof(to_jsonb(OLD) -> 'config' -> 'recovery_codes') = 'array'
       AND EXISTS (SELECT 1 FROM jsonb_array_elements(to_jsonb(OLD) -> 'config' -> 'recovery_codes') e
                    WHERE public.goat_code_used(e)) THEN
      PERFORM public.goat_owner_txn_add_used(OLD.identity_id, OLD.identity_credential_type_id::text,
        (SELECT jsonb_agg(e) FROM jsonb_array_elements(to_jsonb(OLD) -> 'config' -> 'recovery_codes') e
          WHERE public.goat_code_used(e)));
    END IF;
    IF goat_sending_node() IS NOT NULL THEN
      PERFORM public.goat_owner_txn_note('held', OLD.identity_id || ':' || OLD.identity_credential_type_id);
      IF goat_local_node() IS NOT NULL THEN
        SELECT metadata_admin::jsonb INTO md FROM public.identities WHERE id = OLD.identity_id;
        IF FOUND AND NOT goat_row_from_owner(goat_sending_node(), md, md)
           AND coalesce(goat_is_this_node(goat_identity_owner(goat_meta_object(md))), false)
           AND (SELECT reissued FROM public.goat_owner_tries_hour(OLD.identity_id)) THEN
          PERFORM public.goat_owner_reassert_queue(OLD.identity_id, 'credentials', goat_owner_epoch(md), false);
        END IF;
      END IF;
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
    u  jsonb;
  BEGIN
    -- Codes used in a row of the type this transaction deleted, or in one
    -- this site still holds (written here after the sender's last sight of
    -- it), stay used in the row inserted.
    IF jsonb_typeof(to_jsonb(NEW) -> 'config' -> 'recovery_codes') = 'array' THEN
      u := public.goat_owner_txn_used(NEW.identity_id, NEW.identity_credential_type_id::text);
      IF u IS NOT NULL THEN
        NEW := jsonb_populate_record(NEW, jsonb_build_object('config',
                 public.goat_config_with_used(to_jsonb(NEW) -> 'config', u)));
      END IF;
      SELECT jsonb_agg(e) INTO u FROM public.identity_credentials c,
             jsonb_array_elements(CASE WHEN jsonb_typeof(c.config::jsonb -> 'recovery_codes') = 'array'
                                       THEN c.config::jsonb -> 'recovery_codes' ELSE '[]'::jsonb END) e
       WHERE c.identity_id = NEW.identity_id AND c.identity_credential_type_id = NEW.identity_credential_type_id
         AND public.goat_code_used(e);
      IF u IS NOT NULL THEN
        NEW := jsonb_populate_record(NEW, jsonb_build_object('config',
                 public.goat_config_with_used(to_jsonb(NEW) -> 'config', u)));
      END IF;
    END IF;
    IF goat_sending_node() IS NULL OR goat_local_node() IS NULL THEN
      RETURN NEW;
    END IF;
    SELECT metadata_admin::jsonb INTO md FROM public.identities WHERE id = NEW.identity_id;
    IF NOT FOUND OR goat_row_from_owner(goat_sending_node(), md, md) THEN
      RETURN NEW;
    END IF;
    IF EXISTS (SELECT 1 FROM public.identity_credentials
                WHERE identity_id = NEW.identity_id
                  AND identity_credential_type_id = NEW.identity_credential_type_id) THEN
      -- This site still holds a row of the type, which the sender's save
      -- did not delete here: the owner saved the identity again in the same
      -- cut. The owner's row stands; a lookup code used in the dropped row
      -- stays used.
      PERFORM public.goat_owner_merge_used_codes(NEW.identity_id, NEW.identity_credential_type_id::text, to_jsonb(NEW) -> 'config');
    ELSIF public.goat_owner_txn_noted('held', NEW.identity_id || ':' || NEW.identity_credential_type_id) THEN
      RETURN NEW;
    END IF;
    -- Only the owner queues here: a credential row carries no owner_epoch.
    PERFORM goat_owner_reassert_consider(NEW.identity_id, 'credentials', md, NULL);
    PERFORM public.goat_owner_txn_note('dropped', NEW.id::text);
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
         AND public.goat_owner_txn_noted('dropped', NEW.identity_credential_id::text) THEN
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

-- The owner's re-assert after a partition heals (ADR 1205 D6,
-- island-mode-write-inventory.md section 11). Spock keeps the later commit of
-- a row at the site that made it, so another site's allowed save made later
-- in a cut keeps that site's copy of the owner-held fields there. The site
-- that rejected such a row queues the identity when it is the owner, or the
-- former owner (goat_reassert_side); goat_owner_reassert(), run by
-- spock-hub-directives, re-issues the identity's rows; a site receiving the
-- owner's re-issue drops its own rows of the identity first, so the owner's
-- rows and credentials land whole. A re-issue from a site that is not the
-- owner is taken as goat_owner_receive takes any row from it.
--
-- Returns resaved, nothing (no queue entry), gone (the identity is not
-- here), not_owner (this site may not re-issue it; the entry is removed),
-- capped (3 attempts in the last hour; the entry stays) or failed (the
-- attempt is counted). A successful re-issue removes the entry in the same
-- transaction.
CREATE OR REPLACE FUNCTION goat_owner_reassert(p_identity uuid) RETURNS text
LANGUAGE plpgsql SET search_path = pg_catalog, public AS $$
DECLARE
  d     public.goat_owner_reassert_due%ROWTYPE;
  md    jsonb;
  owner boolean;
BEGIN
  SELECT * INTO d FROM public.goat_owner_due(p_identity);
  IF NOT FOUND THEN
    RETURN 'nothing';
  END IF;
  SELECT metadata_admin::jsonb INTO md FROM public.identities WHERE id = p_identity;
  IF NOT FOUND THEN
    PERFORM public.goat_owner_due_end(p_identity, 'drop');
    RETURN 'gone';
  END IF;
  owner := coalesce(goat_is_this_node(goat_identity_owner(goat_meta_object(md))), false);
  IF NOT (owner OR (d.former_owner AND goat_owner_epoch(md) > d.row_epoch)) THEN
    PERFORM public.goat_owner_due_end(p_identity, 'drop');
    RETURN 'not_owner';
  END IF;
  IF (SELECT tries FROM public.goat_owner_tries_hour(p_identity)) >= 3 THEN
    RETURN 'capped';
  END IF;
  BEGIN
    PERFORM public.goat_owner_txn_mark_reissue(p_identity);
    PERFORM public.goat_identity_reissue(p_identity);
    PERFORM public.goat_owner_due_end(p_identity, 'ok');
    RETURN 'resaved';
  EXCEPTION WHEN others THEN
    PERFORM public.goat_owner_due_end(p_identity, 'failed');
    RETURN 'failed';
  END;
END $$;
REVOKE ALL ON FUNCTION goat_owner_reassert(uuid) FROM PUBLIC;

DO $$
BEGIN
  IF (SELECT count(*) FROM pg_attribute WHERE attrelid = 'public.identities'::regclass AND NOT attisdropped
         AND attname IN ('traits', 'metadata_public', 'metadata_admin')) < 3 THEN
    RETURN;
  END IF;
  -- Inside Spock's apply: an identities row deleted by the sending
  -- transaction, kept for that transaction only.
  CREATE OR REPLACE FUNCTION goat_owner_reship_mark() RETURNS trigger
  LANGUAGE plpgsql SET search_path = pg_catalog, public AS $f$
  BEGIN
    IF goat_sending_node() IS NOT NULL THEN
      PERFORM public.goat_owner_txn_note('stash', OLD.id::text, to_jsonb(OLD));
    END IF;
    RETURN OLD;
  END $f$;
  DROP TRIGGER IF EXISTS goat_owner_reship_mark ON public.identities;
  CREATE TRIGGER goat_owner_reship_mark BEFORE DELETE ON public.identities
    FOR EACH ROW EXECUTE FUNCTION goat_owner_reship_mark();
  ALTER TABLE public.identities ENABLE ALWAYS TRIGGER goat_owner_reship_mark;

  -- A re-issue: the same transaction deleted the identity and inserts it
  -- again. From the owner by the deleted row: this site's own rows of the
  -- identity, which the owner does not hold, go first, so the owner's rows
  -- land whole; the credential types they held are noted for the check at
  -- commit. From any other site: this site keeps its traits, metadata_admin
  -- and metadata_public other than its groups, as goat_owner_receive does.
  CREATE OR REPLACE FUNCTION goat_owner_reship_take() RETURNS trigger
  LANGUAGE plpgsql SET search_path = pg_catalog, public AS $f$
  DECLARE
    held jsonb;
    hmd  jsonb;
    op   jsonb;
    np   jsonb;
    r    record;
  BEGIN
    IF goat_sending_node() IS NULL OR goat_local_node() IS NULL THEN
      RETURN NEW;
    END IF;
    held := public.goat_owner_txn_get('stash', NEW.id::text);
    IF held IS NULL THEN
      RETURN NEW;
    END IF;
    hmd := goat_meta_object(held -> 'metadata_admin');
    IF NOT goat_row_from_owner(goat_sending_node(), hmd, NEW.metadata_admin::jsonb) THEN
      op := goat_meta_object(held -> 'metadata_public');
      np := goat_meta_object(NEW.metadata_public::jsonb);
      IF (held -> 'traits') IS DISTINCT FROM NEW.traits::jsonb
         OR hmd IS DISTINCT FROM goat_meta_object(NEW.metadata_admin::jsonb)
         OR (op - 'groups') IS DISTINCT FROM (np - 'groups') THEN
        PERFORM goat_owner_reassert_consider(NEW.id, 'fields', hmd, NEW.metadata_admin::jsonb);
      END IF;
      NEW := jsonb_populate_record(NEW, jsonb_build_object('traits', held -> 'traits', 'metadata_admin', held -> 'metadata_admin'));
      IF (op - 'groups') IS DISTINCT FROM (np - 'groups') THEN
        NEW := jsonb_populate_record(NEW, jsonb_build_object('metadata_public', (op - 'groups')
          || CASE WHEN np ? 'groups' THEN jsonb_build_object('groups', np -> 'groups') ELSE '{}'::jsonb END));
      END IF;
      RETURN NEW;
    END IF;
    IF to_regclass('public.identity_credentials') IS NOT NULL THEN
      FOR r IN SELECT c.identity_credential_type_id::text AS t,
                      (SELECT count(*) FROM public.identity_credential_identifiers ci
                        WHERE ci.identity_credential_id IN (SELECT c2.id FROM public.identity_credentials c2
                                                             WHERE c2.identity_id = NEW.id
                                                               AND c2.identity_credential_type_id = c.identity_credential_type_id))::integer AS n
                 FROM public.identity_credentials c
                WHERE c.identity_id = NEW.id GROUP BY c.identity_credential_type_id LOOP
        PERFORM public.goat_owner_txn_note('aside', NEW.id || ':' || r.t,
                                           jsonb_build_object('idents', r.n, 'sender', goat_sending_node()));
      END LOOP;
      DELETE FROM public.identity_credential_identifiers
       WHERE identity_credential_id IN (SELECT id FROM public.identity_credentials WHERE identity_id = NEW.id);
      DELETE FROM public.identity_credentials WHERE identity_id = NEW.id;
    END IF;
    IF to_regclass('public.identity_verifiable_addresses') IS NOT NULL THEN
      PERFORM public.goat_owner_txn_note('aside', NEW.id || ':@identity_verifiable_addresses',
        jsonb_build_object('idents', (SELECT count(*) FROM public.identity_verifiable_addresses WHERE identity_id = NEW.id),
                           'sender', goat_sending_node()));
      DELETE FROM public.identity_verifiable_addresses WHERE identity_id = NEW.id;
    END IF;
    IF to_regclass('public.identity_recovery_addresses') IS NOT NULL THEN
      PERFORM public.goat_owner_txn_note('aside', NEW.id || ':@identity_recovery_addresses',
        jsonb_build_object('idents', (SELECT count(*) FROM public.identity_recovery_addresses WHERE identity_id = NEW.id),
                           'sender', goat_sending_node()));
      DELETE FROM public.identity_recovery_addresses WHERE identity_id = NEW.id;
    END IF;
    RETURN NEW;
  END $f$;
  DROP TRIGGER IF EXISTS goat_owner_reship_take ON public.identities;
  CREATE TRIGGER goat_owner_reship_take BEFORE INSERT ON public.identities
    FOR EACH ROW EXECUTE FUNCTION goat_owner_reship_take();
  ALTER TABLE public.identities ENABLE ALWAYS TRIGGER goat_owner_reship_take;

  -- At the commit of a re-issue received here: records the identity when it
  -- is left without a first-factor credential type it had here (a second factor, totp or lookup_secret, is the owner's
  -- to reset), with a credential of a type whose rows had identifiers here and
  -- have none now, or without the addresses of a table it had here. A change
  -- Spock's apply could not make is skipped alone, so this is where a re-issue
  -- that would lock the person out at this site shows.
  CREATE OR REPLACE FUNCTION goat_owner_reship_check() RETURNS trigger
  LANGUAGE plpgsql SET search_path = pg_catalog, public AS $f$
  DECLARE
    r record;
    n bigint;
  BEGIN
    IF goat_sending_node() IS NULL THEN
      RETURN NULL;
    END IF;
    FOR r IN SELECT * FROM public.goat_owner_txn_aside(NEW.id) LOOP
      IF left(r.cred_type, 1) = '@' THEN
        IF r.idents > 0 AND to_regclass('public.' || substr(r.cred_type, 2)) IS NOT NULL THEN
          EXECUTE format('SELECT count(*) FROM public.%I WHERE identity_id = $1', substr(r.cred_type, 2)) INTO n USING NEW.id;
          IF n = 0 THEN
            PERFORM public.goat_owner_reship_short_note(NEW.id, r.cred_type, 'address_gone', r.sender);
          END IF;
        END IF;
        CONTINUE;
      END IF;
      IF NOT EXISTS (SELECT 1 FROM public.identity_credentials
                      WHERE identity_id = NEW.id AND identity_credential_type_id::text = r.cred_type) THEN
        IF to_regclass('public.identity_credential_types') IS NULL
           OR NOT EXISTS (SELECT 1 FROM public.identity_credential_types
                           WHERE id::text = r.cred_type AND name IN ('totp', 'lookup_secret')) THEN
          PERFORM public.goat_owner_reship_short_note(NEW.id, r.cred_type, 'type_gone', r.sender);
        END IF;
      ELSIF r.idents > 0 AND to_regclass('public.identity_credential_identifiers') IS NOT NULL
            AND NOT EXISTS (SELECT 1 FROM public.identity_credentials c
                              JOIN public.identity_credential_identifiers ci ON ci.identity_credential_id = c.id
                             WHERE c.identity_id = NEW.id AND c.identity_credential_type_id::text = r.cred_type) THEN
        PERFORM public.goat_owner_reship_short_note(NEW.id, r.cred_type, 'identifier_gone', r.sender);
      END IF;
    END LOOP;
    PERFORM public.goat_owner_txn_forget_aside(NEW.id);
    RETURN NULL;
  END $f$;
  DROP TRIGGER IF EXISTS goat_owner_reship_check ON public.identities;
  CREATE CONSTRAINT TRIGGER goat_owner_reship_check AFTER INSERT ON public.identities
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION goat_owner_reship_check();
  ALTER TABLE public.identities ENABLE ALWAYS TRIGGER goat_owner_reship_check;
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

-- A person's last activity at each site (docs/design/phoenix-provenance.md §4):
-- the record trigger on public.sessions and goat_identity_seen_start(). The
-- table, goat_identity_seen, is in ops/postgres/spock/identity-seen/kratos.sql;
-- both functions name it only when they run, so this file installs without it.
DO $$
BEGIN
  IF to_regclass('public.sessions') IS NULL
     OR (SELECT count(*) FROM pg_attribute WHERE attrelid = to_regclass('public.sessions') AND NOT attisdropped
           AND attname IN ('identity_id', 'issued_at')) < 2 THEN
    RETURN;
  END IF;

  -- Runs as the installer: the role Kratos logs in as needs no right on the
  -- table. A goatnet of one site has no Spock node and writes nothing; there a
  -- NULL site would fail the insert and with it the login. A later login on
  -- the same day writes nothing, so nothing replicates. Kratos stores
  -- issued_at as UTC without zone, so its date is the UTC date at any
  -- session TimeZone.
  CREATE OR REPLACE FUNCTION goat_identity_seen_record() RETURNS trigger
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $f$
  DECLARE
    me text := goat_this_site();
  BEGIN
    IF me IS NULL OR NEW.identity_id IS NULL OR NEW.issued_at IS NULL THEN
      RETURN NULL;
    END IF;
    INSERT INTO public.goat_identity_seen AS s (identity_id, site, seen_on)
    VALUES (NEW.identity_id, me, NEW.issued_at::date)
    ON CONFLICT (identity_id, site) DO UPDATE SET seen_on = EXCLUDED.seen_on
      WHERE s.seen_on < EXCLUDED.seen_on;
    RETURN NULL;
  END $f$;
  REVOKE ALL ON FUNCTION goat_identity_seen_record() FROM PUBLIC;

  -- Created disabled, once: a row written here replicates, and a site applying
  -- a row for a table it lacks stops its subscription. ory-narrow-repset's
  -- identity-seen.yml calls goat_identity_seen_start() once every peer's kratos
  -- database has the table. A re-run of this file keeps the trigger as it is.
  -- Not ENABLE ALWAYS: it fires only at the site where the person logged in.
  IF NOT EXISTS (SELECT 1 FROM pg_trigger
                  WHERE tgname = 'goat_identity_seen_record'
                    AND tgrelid = 'public.sessions'::regclass) THEN
    CREATE TRIGGER goat_identity_seen_record AFTER INSERT ON public.sessions
      FOR EACH ROW EXECUTE FUNCTION goat_identity_seen_record();
    ALTER TABLE public.sessions DISABLE TRIGGER goat_identity_seen_record;
  END IF;

  -- Seeds this site's rows from the sessions it still holds (the latest
  -- issued_at per person) and turns the trigger on, in one transaction. The
  -- lock on public.sessions first waits for the logins in flight and holds new
  -- ones until the transaction ends, so no login falls between the seed's read
  -- and the trigger turning on. Returns 'started', 'on' when the trigger was
  -- already on, or 'no-node' on a goatnet of one site (the trigger is turned
  -- on there too; it writes nothing while the site has no Spock node).
  CREATE OR REPLACE FUNCTION goat_identity_seen_start() RETURNS text
  LANGUAGE plpgsql SET search_path = pg_catalog, public AS $f$
  DECLARE
    me text := goat_this_site();
  BEGIN
    LOCK TABLE public.sessions IN SHARE ROW EXCLUSIVE MODE;
    IF (SELECT tgenabled FROM pg_trigger
         WHERE tgname = 'goat_identity_seen_record'
           AND tgrelid = 'public.sessions'::regclass) <> 'D' THEN
      RETURN 'on';
    END IF;
    IF me IS NOT NULL THEN
      INSERT INTO public.goat_identity_seen AS s (identity_id, site, seen_on)
      SELECT identity_id, me, max(issued_at)::date
        FROM public.sessions
       WHERE identity_id IS NOT NULL AND issued_at IS NOT NULL
       GROUP BY identity_id
      ON CONFLICT (identity_id, site) DO UPDATE SET seen_on = EXCLUDED.seen_on
        WHERE s.seen_on < EXCLUDED.seen_on;
    END IF;
    ALTER TABLE public.sessions ENABLE TRIGGER goat_identity_seen_record;
    RETURN CASE WHEN me IS NULL THEN 'no-node' ELSE 'started' END;
  END $f$;
  REVOKE ALL ON FUNCTION goat_identity_seen_start() FROM PUBLIC;
END $$;
