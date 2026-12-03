-- goat-zenoh-portal registry, migration version 5: the multi-writer schema.
--
-- ADR 1165 step B (docs/design/island-mode-multi-writer.md §3.1, §3.2, §5).
-- Version 1 is the SQLite schema moved to Postgres unchanged; versions 2 to 4
-- (slot leaves, carriage, carriage health) were made for one site and are not
-- classed here: their tables (TablesSince1) are in no replication set. This
-- version
-- reshapes the tables so that two sites writing while cut off from each other
-- either never touch the same row, or write the same row with the same
-- content, or leave a record that the resolution queue shows:
--
--   class 1  topics, topic_schemas and topic_code_examples take an id derived
--            from the values that make them unique, so one topic registered
--            at two sites is one row (inventory P19, P22, P23).
--   class 2  the site a record belongs to is the only site that changes it:
--            data_access_requests.owner_site (P25), slot ranges per site for
--            claims and collection (P1, P7, P14-P16). A write at another site
--            is refused with SQLSTATE GP001 and says which site owns it.
--   class 3  revocations are rows of the insert-only ledger goat_revocations,
--            the ADR 1193 shape: API keys (P6, X1) and grants (P27). The
--            effective state is read from the ledger, never from a column.
--   one-time actions are insert-only rows with a unique key on what may
--            happen once: a decision on a request (data_access_decisions)
--            and the collection of a slot's credential (slot_collections).
--   class 4  a value two sites can create independently is held by a unique
--            index that is not the primary key, and the primary key is made
--            at the writing site: vendors.prefix (P2). Two sites creating
--            the same value each keep their own row; Spock logs the incoming
--            one in spock.exception_log, and value_collisions shows it.
--   local    tables that hold one site's runtime state are listed as local
--            in registry.go and never replicated (§3.2): portal_site,
--            vendor_api_key_digests, audit_events, audit_replay_cursor,
--            vendor_progress, trashgoat_specs.
--
-- Existing rows get ids derived from their own values, so every site that
-- applies this migration to the same rows writes the same ids.
--
-- Every site reaches this version before the registry joins a replication
-- set: it empties the key columns of every org row (UPDATE vendors SET
-- api_key_hash = ''), and that write replicated to a site still at version 4
-- would erase that site's keys.
--
-- Applied once, under the advisory lock in internal/pgstore, in one
-- transaction. Expand only: no column is dropped here. The columns this
-- version stops writing (vendors.api_key_hash and api_key_sha256,
-- grants.status/revoked_at/revoked_by, data_access_requests.status and its
-- decision columns, slots.collected_at) are dropped by a later version.
--
-- ADR 0413: raw SQL, no ORM.

-- ---------------------------------------------------------------- the site
-- This site's name and the goatnet's hub (design §9.1 P5), written by the
-- portal at start from GOAT_SITE and GOAT_HUB_SITE. Local: every site holds
-- its own. An empty site means the portal runs at one site only and every
-- owner check passes, as in version 1. Once set, the site name is never
-- cleared (the portal refuses to start without it).
CREATE TABLE portal_site (
    singleton  BOOLEAN PRIMARY KEY DEFAULT true CHECK (singleton),
    site       TEXT COLLATE "C" NOT NULL DEFAULT '',
    set_at     BIGINT NOT NULL DEFAULT 0,
    hub        TEXT COLLATE "C" NOT NULL DEFAULT ''
);

CREATE FUNCTION portal_site() RETURNS text
LANGUAGE sql STABLE AS $$
  SELECT coalesce((SELECT site FROM portal_site), '')
$$;

-- The hub each site was given, one row per site, replicated: every site
-- sees which hub every other site names. A site writes only its own row
-- (Registry.SetHub, at start). A portal refuses to start when the site it
-- names as hub has recorded a different hub; while any two rows disagree (a
-- misconfigured site, or a hub move part done), portal_hub() is NULL and no
-- site changes a record with no owner.
CREATE TABLE portal_hub_views (
    site    TEXT COLLATE "C" PRIMARY KEY,
    hub     TEXT COLLATE "C" NOT NULL,
    set_at  BIGINT NOT NULL
);

CREATE FUNCTION portal_hub_views_own_row() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  -- A site configured as its own hub (portal_site.hub, whether or not the
  -- other sites agree) may remove another site's row: one that is retired or severed
  -- keeps its last row, which would leave portal_hub() NULL at every site
  -- (Registry.ForgetHubView, `goat-zenoh-portal hub-view-forget`).
  IF TG_OP = 'DELETE' AND portal_site() <> ''
     AND portal_site() = (SELECT hub FROM portal_site) THEN
    RETURN OLD;
  END IF;
  IF portal_site() <> '' AND coalesce(NEW.site, OLD.site) <> portal_site() THEN
    RAISE EXCEPTION USING ERRCODE = 'GP001',
      MESSAGE = format('the hub recorded for site %s is written only at that site; this is site %s',
                       coalesce(NEW.site, OLD.site), portal_site());
  END IF;
  RETURN coalesce(NEW, OLD);
END $$;
CREATE TRIGGER portal_hub_views_own_row BEFORE INSERT OR UPDATE OR DELETE ON portal_hub_views
  FOR EACH ROW EXECUTE FUNCTION portal_hub_views_own_row();

-- The hub this site was given, or NULL while the sites' recorded hubs
-- disagree.
CREATE FUNCTION portal_hub() RETURNS text
LANGUAGE sql STABLE AS $$
  SELECT CASE WHEN EXISTS (SELECT 1 FROM portal_hub_views v WHERE v.hub <> h.hub)
              THEN NULL ELSE h.hub END
    FROM (SELECT coalesce((SELECT hub FROM portal_site), '') AS hub) h
$$;

-- Refuse a write to a record another site owns. A record with no owner (a
-- row made before this version, a slot outside every range) belongs to the
-- hub, so at most one site changes it while the sites are cut off; while the
-- sites disagree on the hub, no site does. An empty portal_site() passes
-- everything.
CREATE FUNCTION portal_require_owner(p_owner text, p_what text) RETURNS void
LANGUAGE plpgsql STABLE AS $$
DECLARE v_owner text := coalesce(nullif(p_owner, ''), portal_hub());
BEGIN
  IF portal_site() <> '' AND v_owner IS NULL THEN
    RAISE EXCEPTION USING
      ERRCODE = 'GP001',
      MESSAGE = format('%s belongs to the hub, and the sites name different hubs (portal_hub_views)', p_what),
      HINT    = 'set one GOAT_HUB_SITE (goatnet_hub_site) at every site and restart each portal; until they agree no site changes it';
  END IF;
  IF portal_site() <> '' AND v_owner <> portal_site() THEN
    RAISE EXCEPTION USING
      ERRCODE = 'GP001',
      MESSAGE = format('%s belongs to site %s, and this is site %s', p_what, nullif(v_owner, ''), portal_site()),
      HINT    = format('make this change at site %s; while that site is cut off, it waits until the link returns', nullif(v_owner, ''));
  END IF;
END $$;

-- A 53-bit id derived from values: small enough that a browser's JSON number
-- holds it exactly.
CREATE FUNCTION portal_derived_id(VARIADIC p_parts text[]) RETURNS bigint
LANGUAGE sql IMMUTABLE STRICT AS $$
  SELECT ('x' || substr(md5(array_to_string(p_parts, chr(31))), 1, 16))::bit(64)::bigint & 9007199254740991
$$;

-- ---------------------------------------------------------------- class 1: derived ids
ALTER TABLE topics              ALTER COLUMN id DROP IDENTITY IF EXISTS;
ALTER TABLE topic_schemas       ALTER COLUMN id DROP IDENTITY IF EXISTS;
ALTER TABLE topic_code_examples ALTER COLUMN id DROP IDENTITY IF EXISTS;

-- A row inserted without an id gets the derived one. A row inserted with an
-- id keeps it; Spock's apply, which does not fire this trigger, always does.
CREATE FUNCTION portal_derive_row_id() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.id IS NULL THEN
    CASE TG_TABLE_NAME
      WHEN 'topics' THEN
        NEW.id := portal_derived_id('topic', NEW.vendor_prefix, NEW.key_pattern);
      WHEN 'topic_schemas' THEN
        NEW.id := portal_derived_id('topic_schema', NEW.topic_id::text, NEW.version::text);
      WHEN 'topic_code_examples' THEN
        NEW.id := portal_derived_id('topic_code_example', NEW.topic_id::text, NEW.language);
    END CASE;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER topics_derive_id BEFORE INSERT ON topics
  FOR EACH ROW EXECUTE FUNCTION portal_derive_row_id();
CREATE TRIGGER topic_schemas_derive_id BEFORE INSERT ON topic_schemas
  FOR EACH ROW EXECUTE FUNCTION portal_derive_row_id();
CREATE TRIGGER topic_code_examples_derive_id BEFORE INSERT ON topic_code_examples
  FOR EACH ROW EXECUTE FUNCTION portal_derive_row_id();

-- The order schemas were uploaded in, which the id no longer gives: "latest"
-- is the newest upload. Rows from before this version keep their old id as
-- their order, which is smaller than any microsecond clock reading.
ALTER TABLE topic_schemas ADD COLUMN uploaded_order BIGINT;
UPDATE topic_schemas SET uploaded_order = id;
ALTER TABLE topic_schemas ALTER COLUMN uploaded_order SET NOT NULL,
                          ALTER COLUMN uploaded_order SET DEFAULT (extract(epoch FROM clock_timestamp()) * 1000000)::bigint;

-- ---------------------------------------------------------------- class 4: vendors keyed per site
-- The prefix stays unique, now as a unique index that is not the primary key;
-- the primary key is a uuid made by the site that creates the org. Tables
-- that reference an org by prefix keep doing so (the prefix is still unique);
-- what belongs to one org instance, its API keys, references the id.
ALTER TABLE vendors ADD COLUMN id TEXT COLLATE "C";
UPDATE vendors SET id = md5('goat-portal-vendor:' || prefix)::uuid::text;
ALTER TABLE vendors ALTER COLUMN id SET NOT NULL,
                    ALTER COLUMN id SET DEFAULT gen_random_uuid()::text;

DO $$
DECLARE r record;
BEGIN
  FOR r IN SELECT conrelid::regclass AS tbl, conname FROM pg_constraint
            WHERE contype = 'f' AND confrelid = 'vendors'::regclass LOOP
    EXECUTE format('ALTER TABLE %s DROP CONSTRAINT %I', r.tbl, r.conname);
  END LOOP;
END $$;
ALTER TABLE vendors DROP CONSTRAINT vendors_pkey;
ALTER TABLE vendors ADD CONSTRAINT vendors_pkey PRIMARY KEY (id);
ALTER TABLE vendors ADD CONSTRAINT vendors_prefix_key UNIQUE (prefix);
ALTER TABLE topics ADD CONSTRAINT topics_vendor_prefix_fkey
  FOREIGN KEY (vendor_prefix) REFERENCES vendors(prefix) ON DELETE CASCADE;
ALTER TABLE envelopes ADD CONSTRAINT envelopes_anchor_fkey
  FOREIGN KEY (anchor) REFERENCES vendors(prefix) ON DELETE CASCADE;
ALTER TABLE vendor_topic_activity ADD CONSTRAINT vendor_topic_activity_prefix_fkey
  FOREIGN KEY (prefix) REFERENCES vendors(prefix) ON DELETE CASCADE;
-- vendor_progress is local (design §3.2, inventory D6) and loses its foreign
-- key, dropped above: a foreign key from a local table to a replicated one
-- would be cascaded by one site's delete and not by another's.

-- ---------------------------------------------------------------- class 3: the revocation ledger
-- The ADR 1193 ledger, in this database (design §3.1 class 3: "the same
-- ledger shape in their own databases"). Insert-only and replicated. A
-- subject is revoked while any revoke event for it is not named by a
-- reinstate event; no timestamp enters that decision.
CREATE TABLE goat_revocations (
    id          uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    kind        text        NOT NULL CHECK (kind IN (
                    'portal.api_key',   -- a vendor_api_keys row retired (rotation, rekey, collect)
                    'portal.grant')),   -- a grants row revoked
    subject_id  text        NOT NULL,
    action      text        NOT NULL CHECK (action IN ('revoke', 'reinstate')),
    at          timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor       text        NOT NULL DEFAULT current_user,
    site        text        NOT NULL DEFAULT portal_site(),
    cancels     uuid[],
    CONSTRAINT goat_revocations_cancels_on_reinstate CHECK (action = 'reinstate' OR cancels IS NULL)
);
CREATE INDEX goat_revocations_subject ON goat_revocations (kind, subject_id);

CREATE FUNCTION goat_revocations_immutable() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION '% is insert-only', TG_TABLE_NAME;
END $$;
CREATE TRIGGER goat_revocations_immutable BEFORE UPDATE OR DELETE ON goat_revocations
  FOR EACH ROW EXECUTE FUNCTION goat_revocations_immutable();
ALTER TABLE goat_revocations ENABLE ALWAYS TRIGGER goat_revocations_immutable;

CREATE FUNCTION goat_revoked(p_kind text, p_subject text) RETURNS boolean
LANGUAGE sql STABLE AS $$
  SELECT EXISTS (
    SELECT 1 FROM goat_revocations r
     WHERE r.kind = p_kind AND r.subject_id = p_subject AND r.action = 'revoke'
       AND NOT EXISTS (
         SELECT 1 FROM goat_revocations c
          WHERE c.kind = p_kind AND c.subject_id = p_subject AND c.action = 'reinstate'
            AND r.id = ANY (c.cancels)))
$$;

CREATE FUNCTION goat_revoke(p_kind text, p_subject text, p_actor text DEFAULT current_user)
RETURNS void LANGUAGE sql AS $$
  INSERT INTO goat_revocations (kind, subject_id, action, actor) VALUES (p_kind, p_subject, 'revoke', p_actor)
$$;

CREATE FUNCTION goat_reinstate(p_kind text, p_subject text, p_actor text DEFAULT current_user)
RETURNS void LANGUAGE sql AS $$
  INSERT INTO goat_revocations (kind, subject_id, action, actor, cancels)
  SELECT p_kind, p_subject, 'reinstate', p_actor, coalesce(array_agg(r.id ORDER BY r.id), '{}')
    FROM goat_revocations r
   WHERE r.kind = p_kind AND r.subject_id = p_subject AND r.action = 'revoke'
$$;

-- Rows other than goat_revocations that are insert-only: refuse an UPDATE
-- from any writer, Spock's apply included. A DELETE stays possible, so an
-- org's rows still go with the org (foreign-key cascade).
CREATE FUNCTION portal_insert_only() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION '% is insert-only: a change is a new row', TG_TABLE_NAME;
END $$;

-- ---------------------------------------------------------------- slot assignments
-- Each claim of a slot is one assignment, named by an id made at the claiming
-- site. What happens once per tenant (collecting the credential) is keyed on
-- the assignment, so a slot reused later starts clean. collect_round counts
-- the resets of the collection within one assignment (a hand-over to another
-- person, a re-collect reissue): one collection per assignment and round.
ALTER TABLE slots ADD COLUMN assignment_id TEXT COLLATE "C";
ALTER TABLE slots ADD COLUMN collect_round BIGINT NOT NULL DEFAULT 0;
UPDATE slots SET assignment_id = md5('goat-portal-assignment:' || slot_id || ':' || coalesce(assigned_at, 0))::uuid::text
 WHERE assigned_to IS NOT NULL;

-- ---------------------------------------------------------------- API keys as rows (X1, X9)
-- A vendor's API key is a row, never a column of the vendors row: a write to
-- any other column of the vendors row at another site can no longer carry an
-- old key back. Retiring a key is a goat_revocations row ('portal.api_key').
CREATE TABLE vendor_api_keys (
    id              TEXT COLLATE "C" PRIMARY KEY DEFAULT gen_random_uuid()::text,
    vendor_id       TEXT COLLATE "C" NOT NULL REFERENCES vendors(id) ON DELETE CASCADE,
    -- bcrypt hash; empty on a key minted with its digest only.
    api_key_hash    TEXT COLLATE "C" NOT NULL DEFAULT '',
    -- hex(sha256(token)), the indexed lookup key; empty on a key minted before
    -- the digest existed (its digest is then learnt locally, below).
    api_key_sha256  TEXT COLLATE "C" NOT NULL DEFAULT '',
    created_at      BIGINT NOT NULL,
    site            TEXT COLLATE "C" NOT NULL DEFAULT portal_site(),
    -- For the org of a slot (vendors.prefix = slots.slot_id): the slot's
    -- assignment and collect round when the key was made. A key made under
    -- another assignment or an earlier round does not authenticate, at any
    -- site, whatever the ledger holds: a revocation keyed on the holder, not
    -- on the key ids one site happened to see (design §3.1 class 3).
    assignment_id   TEXT COLLATE "C",
    collect_round   BIGINT,
    CHECK (api_key_hash <> '' OR api_key_sha256 <> '')
);
CREATE INDEX vendor_api_keys_vendor_idx ON vendor_api_keys (vendor_id);
-- A digest is a value; two rows holding one would be one token for two orgs.
CREATE UNIQUE INDEX vendor_api_keys_sha256_key ON vendor_api_keys (api_key_sha256) WHERE api_key_sha256 <> '';
CREATE TRIGGER vendor_api_keys_insert_only BEFORE UPDATE ON vendor_api_keys
  FOR EACH ROW EXECUTE FUNCTION portal_insert_only();
ALTER TABLE vendor_api_keys ENABLE ALWAYS TRIGGER vendor_api_keys_insert_only;

-- A key inserted for a slot's org without an assignment takes the slot's
-- current one. Spock's apply, which does not fire this trigger, keeps the
-- values the minting site wrote.
CREATE FUNCTION portal_stamp_api_key_round() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.assignment_id IS NULL AND NEW.collect_round IS NULL THEN
    SELECT s.assignment_id, s.collect_round INTO NEW.assignment_id, NEW.collect_round
      FROM vendors v JOIN slots s ON s.slot_id = v.prefix
     WHERE v.id = NEW.vendor_id;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER vendor_api_keys_stamp_round BEFORE INSERT ON vendor_api_keys
  FOR EACH ROW EXECUTE FUNCTION portal_stamp_api_key_round();

-- The digest a site learns when a key minted before digests authenticates
-- there (inventory P35). Local: a runtime write never rides on a replicated
-- row (X9). Each site learns it on the first use there.
CREATE TABLE vendor_api_key_digests (
    key_id          TEXT COLLATE "C" PRIMARY KEY,
    api_key_sha256  TEXT COLLATE "C" NOT NULL,
    learnt_at       BIGINT NOT NULL
);
CREATE INDEX vendor_api_key_digests_sha256_idx ON vendor_api_key_digests (api_key_sha256);

INSERT INTO vendor_api_keys (id, vendor_id, api_key_hash, api_key_sha256, created_at, site)
SELECT md5('goat-portal-api-key:' || prefix)::uuid::text, id, api_key_hash, api_key_sha256, created_at, ''
  FROM vendors
 WHERE api_key_hash <> '' OR api_key_sha256 <> '';
UPDATE vendors SET api_key_hash = '', api_key_sha256 = '' WHERE api_key_hash <> '' OR api_key_sha256 <> '';
ALTER TABLE vendors ALTER COLUMN api_key_hash SET DEFAULT '',
                    ALTER COLUMN api_key_sha256 SET DEFAULT '';
ALTER TABLE vendors ADD CONSTRAINT vendors_holds_no_key CHECK (api_key_hash = '' AND api_key_sha256 = '');

-- Whether a key authenticates: not retired in the ledger, and, for a slot's
-- org, made under the slot's current assignment and no earlier collect round.
-- A hand-over or a re-collect reissue advances the round at the slot's owner
-- site; when that row arrives, every key of the earlier round stops, including
-- one another site made while cut off.
CREATE FUNCTION portal_api_key_live(p_key text) RETURNS boolean
LANGUAGE sql STABLE AS $$
  SELECT coalesce((
    SELECT NOT goat_revoked('portal.api_key', k.id)
       AND NOT EXISTS (
         SELECT 1 FROM slots s
          WHERE s.slot_id = v.prefix
            AND (s.assignment_id IS DISTINCT FROM k.assignment_id
                 OR coalesce(k.collect_round, -1) < s.collect_round))
      FROM vendor_api_keys k JOIN vendors v ON v.id = k.vendor_id
     WHERE k.id = p_key), false)
$$;

-- The orgs a presented digest authenticates as: live keys only.
CREATE FUNCTION portal_vendor_ids_for_digest(p_sha256 text) RETURNS SETOF text
LANGUAGE sql STABLE AS $$
  SELECT k.vendor_id FROM vendor_api_keys k
   WHERE p_sha256 <> '' AND k.api_key_sha256 = p_sha256 AND portal_api_key_live(k.id)
  UNION
  SELECT k.vendor_id FROM vendor_api_key_digests d JOIN vendor_api_keys k ON k.id = d.key_id
   WHERE p_sha256 <> '' AND d.api_key_sha256 = p_sha256 AND portal_api_key_live(k.id)
$$;

-- A new key for the org; every key of the org this site holds and has not
-- retired is retired in the same transaction. Returns the new key's id. The
-- org of a slot is rekeyed only at the slot's owner site (GP001 elsewhere), so
-- a site cut off from the owner cannot mint a key for the slot's holder.
CREATE FUNCTION portal_rotate_api_key(p_prefix text, p_hash text, p_sha256 text, p_actor text DEFAULT current_user)
RETURNS text LANGUAGE plpgsql AS $$
DECLARE v_id text; k_id text; old_id text;
BEGIN
  SELECT id INTO v_id FROM vendors WHERE prefix = p_prefix;
  IF NOT FOUND THEN
    RAISE EXCEPTION USING ERRCODE = 'P0002', MESSAGE = format('org %s not found', p_prefix);
  END IF;
  IF EXISTS (SELECT 1 FROM slots WHERE slot_id = p_prefix) THEN
    PERFORM portal_require_slot_owner(p_prefix);
  END IF;
  INSERT INTO vendor_api_keys (vendor_id, api_key_hash, api_key_sha256, created_at)
  VALUES (v_id, coalesce(p_hash, ''), coalesce(p_sha256, ''), extract(epoch FROM now())::bigint)
  RETURNING id INTO k_id;
  FOR old_id IN SELECT id FROM vendor_api_keys
                 WHERE vendor_id = v_id AND id <> k_id AND NOT goat_revoked('portal.api_key', id) LOOP
    PERFORM goat_revoke('portal.api_key', old_id, p_actor);
  END LOOP;
  RETURN k_id;
END $$;

-- ---------------------------------------------------------------- grants: revocation from the ledger (P27)
INSERT INTO goat_revocations (id, kind, subject_id, action, at, actor, site)
SELECT md5('goat-portal-grant-revoked:' || id)::uuid, 'portal.grant', id, 'revoke',
       to_timestamp(coalesce(revoked_at, created_at)), coalesce(revoked_by, ''), ''
  FROM grants WHERE status = 'revoked';

-- The grants as every reader sees them: status, revoked_at and revoked_by
-- come from the ledger.
CREATE VIEW grants_effective AS
SELECT g.id, g.grantee_kind, g.grantee_id, g.producer, g.action, g.granted_by, g.justification,
       g.effective_from, g.effective_to,
       CASE WHEN r.at IS NULL THEN 'active' ELSE 'revoked' END::text COLLATE "C" AS status,
       g.created_at,
       extract(epoch FROM r.at)::bigint AS revoked_at,
       r.actor::text COLLATE "C" AS revoked_by
  FROM grants g
  LEFT JOIN LATERAL (
    SELECT v.at, v.actor FROM goat_revocations v
     WHERE v.kind = 'portal.grant' AND v.subject_id = g.id AND goat_revoked('portal.grant', g.id)
     ORDER BY v.at, v.id LIMIT 1) r ON true;

CREATE TRIGGER grants_insert_only BEFORE UPDATE ON grants
  FOR EACH ROW EXECUTE FUNCTION portal_insert_only();
ALTER TABLE grants ENABLE ALWAYS TRIGGER grants_insert_only;

-- ---------------------------------------------------------------- requests: owner site and decisions (P25)
ALTER TABLE data_access_requests ADD COLUMN owner_site TEXT COLLATE "C" NOT NULL DEFAULT '';
ALTER TABLE data_access_requests ALTER COLUMN owner_site SET DEFAULT portal_site();

-- One decision per request, ever: approve or decline is an insert, and the
-- unique request_id makes it once. The id is made at the deciding site, so a
-- second decision made elsewhere reaches the resolution queue (class 4).
CREATE TABLE data_access_decisions (
    id          TEXT COLLATE "C" PRIMARY KEY DEFAULT gen_random_uuid()::text,
    request_id  TEXT COLLATE "C" NOT NULL REFERENCES data_access_requests(id) ON DELETE CASCADE,
    decision    TEXT COLLATE "C" NOT NULL CHECK (decision IN ('approved', 'declined')),
    grant_id    TEXT COLLATE "C",
    decided_by  TEXT COLLATE "C" NOT NULL,
    decided_at  BIGINT NOT NULL,
    note        TEXT COLLATE "C" NOT NULL DEFAULT '',
    site        TEXT COLLATE "C" NOT NULL DEFAULT portal_site(),
    CONSTRAINT data_access_decisions_request_key UNIQUE (request_id),
    CHECK ((decision = 'approved') = (grant_id IS NOT NULL))
);
CREATE TRIGGER data_access_decisions_insert_only BEFORE UPDATE ON data_access_decisions
  FOR EACH ROW EXECUTE FUNCTION portal_insert_only();
ALTER TABLE data_access_decisions ENABLE ALWAYS TRIGGER data_access_decisions_insert_only;

INSERT INTO data_access_decisions (id, request_id, decision, grant_id, decided_by, decided_at, note, site)
SELECT md5('goat-portal-decision:' || id)::uuid::text, id, status,
       CASE WHEN status = 'approved' THEN coalesce(grant_id, '') END,
       coalesce(decided_by, ''), coalesce(decided_at, created_at), note, ''
  FROM data_access_requests WHERE status IN ('approved', 'declined');

CREATE VIEW data_access_requests_effective AS
SELECT q.id, q.requester_id, q.requester_label, q.producer, q.grantee_kind, q.grantee_id, q.justification,
       coalesce(d.decision, 'pending')::text COLLATE "C" AS status,
       q.created_at, d.decided_by, d.decided_at, d.grant_id, coalesce(d.note, '')::text COLLATE "C" AS note,
       q.owner_site
  FROM data_access_requests q
  LEFT JOIN data_access_decisions d ON d.request_id = q.id;

-- Decide a request: at its owner site only, once. Raises P0002 for an unknown
-- request, GP001 at a site that does not own it, GP002 when already decided.
CREATE FUNCTION portal_decide_request(p_id text, p_decision text, p_by text, p_grant_id text, p_note text)
RETURNS void LANGUAGE plpgsql AS $$
DECLARE v_owner text;
BEGIN
  SELECT owner_site INTO v_owner FROM data_access_requests WHERE id = p_id;
  IF NOT FOUND THEN
    RAISE EXCEPTION USING ERRCODE = 'P0002', MESSAGE = format('request %s not found', p_id);
  END IF;
  PERFORM portal_require_owner(v_owner, format('access request %s', p_id));
  BEGIN
    INSERT INTO data_access_decisions (request_id, decision, grant_id, decided_by, decided_at, note)
    VALUES (p_id, p_decision, nullif(p_grant_id, ''), p_by, extract(epoch FROM now())::bigint, coalesce(p_note, ''));
  EXCEPTION WHEN unique_violation THEN
    RAISE EXCEPTION USING ERRCODE = 'GP002', MESSAGE = format('access request %s is already decided', p_id);
  END;
END $$;

-- ---------------------------------------------------------------- slots: ranges, assignments, collection (P1, P7)
-- The pool is cut into per-site ranges before any site is cut off. A slot is
-- owned by the site whose range holds its idx; a slot in no range belongs to
-- the hub (portal_require_owner), and no site claims it. A portal with a site
-- name refuses to start without ranges.
CREATE TABLE slot_ranges (
    site  TEXT COLLATE "C" NOT NULL,
    lo    BIGINT NOT NULL,
    hi    BIGINT NOT NULL,
    PRIMARY KEY (site, lo),
    CHECK (lo >= 0 AND hi >= lo)
);

-- Two ranges never overlap, so a slot has one owner. Every site starts from
-- the same declared list and a portal refuses a start whose list differs from
-- the rows it holds (EnsureSlotRanges); this refuses an overlapping row
-- written any other way at this site.
CREATE FUNCTION portal_slot_ranges_disjoint() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE o slot_ranges%ROWTYPE;
BEGIN
  SELECT * INTO o FROM slot_ranges
   WHERE NEW.lo <= hi AND lo <= NEW.hi AND NOT (site = NEW.site AND lo = NEW.lo) LIMIT 1;
  IF FOUND THEN
    RAISE EXCEPTION USING ERRCODE = 'check_violation',
      MESSAGE = format('slot range %s:%s-%s overlaps %s:%s-%s', NEW.site, NEW.lo, NEW.hi, o.site, o.lo, o.hi);
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER slot_ranges_disjoint BEFORE INSERT OR UPDATE ON slot_ranges
  FOR EACH ROW EXECUTE FUNCTION portal_slot_ranges_disjoint();

-- The site whose range holds the slot. The trigger above refuses an overlap
-- written here, but Spock's apply fires no ordinary trigger, so ranges
-- written at two cut-off sites can overlap once both arrive. A slot that more
-- than one range holds has no owner site: it is the hub's
-- (portal_require_owner), and no site claims it.
CREATE FUNCTION portal_slot_owner(p_idx bigint) RETURNS text
LANGUAGE sql STABLE AS $$
  SELECT CASE WHEN count(DISTINCT site) = 1 THEN min(site) ELSE '' END
    FROM slot_ranges WHERE p_idx BETWEEN lo AND hi
$$;

-- Whether this site may claim the slot: always at a portal with no site name
-- or while no range is declared; otherwise only when this site's range is
-- the only one holding it.
CREATE FUNCTION portal_slot_claimable(p_idx bigint) RETURNS boolean
LANGUAGE sql STABLE AS $$
  SELECT portal_site() = '' OR NOT EXISTS (SELECT 1 FROM slot_ranges)
      OR (portal_site() <> '' AND portal_slot_owner(p_idx) = portal_site())
$$;

CREATE TABLE slot_collections (
    id             TEXT COLLATE "C" PRIMARY KEY DEFAULT gen_random_uuid()::text,
    slot_id        TEXT COLLATE "C" NOT NULL REFERENCES slots(slot_id),
    assignment_id  TEXT COLLATE "C" NOT NULL,
    round          BIGINT NOT NULL DEFAULT 0,
    collected_at   BIGINT NOT NULL,
    site           TEXT COLLATE "C" NOT NULL DEFAULT portal_site(),
    CONSTRAINT slot_collections_assignment_key UNIQUE (slot_id, assignment_id, round)
);
CREATE TRIGGER slot_collections_insert_only BEFORE UPDATE ON slot_collections
  FOR EACH ROW EXECUTE FUNCTION portal_insert_only();
ALTER TABLE slot_collections ENABLE ALWAYS TRIGGER slot_collections_insert_only;

INSERT INTO slot_collections (id, slot_id, assignment_id, collected_at, site)
SELECT md5('goat-portal-collection:' || slot_id || ':' || assignment_id)::uuid::text, slot_id, assignment_id, collected_at, ''
  FROM slots WHERE collected_at IS NOT NULL AND assignment_id IS NOT NULL;

CREATE VIEW slots_effective AS
SELECT s.slot_id, s.idx, s.assigned_to, s.assigned_at, s.cert_minted_at, s.bundle_token, s.bundle_path,
       s.bundle_minted_at, s.revoked_at, s.enrolled_by, s.node_class, s.autonomy, s.affiliation, s.workloads,
       s.enrolled_at, s.identity_id,
       (SELECT min(c.collected_at) FROM slot_collections c
         WHERE c.slot_id = s.slot_id AND c.assignment_id = s.assignment_id
           AND c.round = s.collect_round) AS collected_at,
       s.lifecycle_class, s.generation, s.assignment_id, s.collect_round
  FROM slots s;

-- Refuse a change to a slot another site's range holds.
CREATE FUNCTION portal_require_slot_owner(p_slot text) RETURNS void
LANGUAGE plpgsql STABLE AS $$
DECLARE v_idx bigint;
BEGIN
  SELECT idx INTO v_idx FROM slots WHERE slot_id = p_slot;
  IF NOT FOUND THEN
    RAISE EXCEPTION USING ERRCODE = 'P0002', MESSAGE = format('slot %s not found', p_slot);
  END IF;
  PERFORM portal_require_owner(portal_slot_owner(v_idx), format('slot %s', p_slot));
END $$;

-- Record that the slot's tenant collected their credential: at the slot's
-- owner site, once per assignment and collect round, and only while the slot
-- is still at the generation the credential was minted for and linked to the
-- identity that collected it (GHSA-rr3p). Raises GP001 elsewhere, GP002 when
-- this round was already collected, and GP003 when the slot moved on (a
-- hand-over, a rotate or a reissue in between). Returns the collection time.
CREATE FUNCTION portal_collect_slot(p_slot text, p_generation bigint, p_identity text) RETURNS bigint
LANGUAGE plpgsql AS $$
DECLARE v slots%ROWTYPE; t bigint := extract(epoch FROM now())::bigint;
BEGIN
  PERFORM portal_require_slot_owner(p_slot);
  SELECT * INTO v FROM slots WHERE slot_id = p_slot FOR UPDATE;
  IF NOT FOUND OR v.assigned_to IS NULL OR v.assignment_id IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'P0002', MESSAGE = format('slot %s is not assigned', p_slot);
  END IF;
  IF v.generation <> p_generation
     OR lower(v.identity_id) IS DISTINCT FROM lower(nullif(p_identity, '')) THEN
    RAISE EXCEPTION USING ERRCODE = 'GP003',
      MESSAGE = format('slot %s is no longer at generation %s for the identity it was collected by', p_slot, p_generation);
  END IF;
  BEGIN
    INSERT INTO slot_collections (slot_id, assignment_id, round, collected_at)
    VALUES (p_slot, v.assignment_id, v.collect_round, t);
  EXCEPTION WHEN unique_violation THEN
    RAISE EXCEPTION USING ERRCODE = 'GP002', MESSAGE = format('slot %s was already collected', p_slot);
  END;
  RETURN t;
END $$;

-- ---------------------------------------------------------------- the resolution queue (class 4)
-- Every value two sites created while cut off. Spock refuses the incoming row
-- at each site with a unique violation on a key that is not the primary key
-- and logs it in spock.exception_log; this reads those rows back with the
-- value that collided. It also lists the invariants across rows that each
-- site checks only against its own rows (inventory X3): an org with more
-- than one live API key after two sites rotated it. Empty where Spock is not
-- installed.
CREATE FUNCTION portal_value_collisions()
RETURNS TABLE (kind text, table_name text, value text, detail text, remote_origin text, logged_at timestamptz)
LANGUAGE plpgsql STABLE AS $$
BEGIN
  RETURN QUERY
  SELECT 'invariant'::text, 'vendor_api_keys'::text, v.prefix::text,
         format('%s live API keys', count(*)), ''::text, NULL::timestamptz
    FROM vendors v JOIN vendor_api_keys k ON k.vendor_id = v.id
   WHERE portal_api_key_live(k.id)
   GROUP BY v.prefix HAVING count(*) > 1;
  IF to_regclass('spock.exception_log') IS NULL THEN
    RETURN;
  END IF;
  RETURN QUERY EXECUTE $q$
    WITH e AS (
      SELECT x.table_name::text AS tbl, x.remote_new_tup AS tup, x.remote_origin::text AS origin,
             x.retry_errored_at AS at, x.error_message AS msg,
             substring(x.error_message FROM 'unique constraint "([^"]+)"') AS con
        FROM spock.exception_log x
       WHERE x.table_schema = current_schema() AND x.error_message LIKE '%23505%')
    SELECT 'collision'::text, e.tbl, (
             SELECT string_agg(t->>'value', ',' ORDER BY k.ord)
               FROM pg_class ic JOIN pg_index i ON i.indexrelid = ic.oid
               CROSS JOIN LATERAL unnest(i.indkey) WITH ORDINALITY AS k(attnum, ord)
               JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = k.attnum
               JOIN LATERAL jsonb_array_elements(e.tup) t ON t->>'attname' = a.attname
              WHERE ic.relname = e.con AND ic.relnamespace = current_schema()::regnamespace),
           e.con, e.origin, e.at
      FROM e
  $q$;
END $$;

CREATE VIEW value_collisions AS SELECT * FROM portal_value_collisions();

-- Re-issue an org's row with the same id, so a site that refused it at a
-- collision receives it as a new row once the losing row is gone (the hub's
-- resolution, as goat_identity_resave does for the identity store). The org's API key
-- rows never collided and are already at every site. Triggers and foreign-key
-- actions are off for the delete and re-insert (session_replication_role),
-- so nothing that references the org is cascaded away. Run by the hub's
-- resolution tooling as a superuser; the portal itself never calls it.
CREATE FUNCTION portal_resave_vendor(p_id text) RETURNS void
LANGUAGE plpgsql AS $$
BEGIN
  SET LOCAL session_replication_role = replica;
  CREATE TEMP TABLE r_v ON COMMIT DROP AS SELECT * FROM vendors WHERE id = p_id;
  IF NOT EXISTS (SELECT 1 FROM r_v) THEN
    RAISE EXCEPTION USING ERRCODE = 'P0002', MESSAGE = format('org row %s is not here', p_id);
  END IF;
  DELETE FROM vendors WHERE id = p_id;
  INSERT INTO vendors SELECT * FROM r_v;
END $$;

-- Remove one slot range. Only the hub does it, while every site records that
-- hub, or a portal at one site: the recovery when the stored ranges overlap
-- (ranges written at two cut-off sites), and the first step of changing the
-- list (Registry.RemoveSlotRange, `goat-zenoh-portal slot-range-remove`).
CREATE FUNCTION portal_remove_slot_range(p_site text, p_lo bigint, p_hi bigint) RETURNS integer
LANGUAGE plpgsql AS $$
DECLARE n integer;
BEGIN
  IF portal_site() <> '' AND portal_hub() IS DISTINCT FROM portal_site() THEN
    RAISE EXCEPTION USING ERRCODE = 'GP001',
      MESSAGE = format('a slot range is removed only at the hub (%s); this is site %s',
                       coalesce(portal_hub(), 'the sites record different hubs'), portal_site());
  END IF;
  DELETE FROM slot_ranges WHERE site = p_site AND lo = p_lo AND hi = p_hi;
  GET DIAGNOSTICS n = ROW_COUNT;
  RETURN n;
END $$;
