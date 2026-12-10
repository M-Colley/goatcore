-- SPDX-License-Identifier: Apache-2.0
--
-- change-journal: a compacted record of row changes, kept per database, that a
-- peer which was disconnected catches up from by watermark.
--
-- Install with install.sh (idempotent). Everything lives in schema "cj".
--
--   capture   a row trigger on each tracked table (ENABLE ALWAYS, so it also
--             fires for rows logical replication applies) upserts, in the same
--             transaction, the row's new image or a delete marker keyed by
--             (table, key). A newer change to the same row replaces the entry:
--             that is the compaction. No replication slot and no retained WAL.
--   settle    cj.settle() gives each committed entry its journal order (seq)
--             and the origin and commit time Postgres recorded for its
--             transaction. An entry is served only once settled, so a peer's
--             watermark never passes a transaction that commits later.
--   serve     cj.changes_since(after_seq, lim) returns entries in journal order.
--   apply     CALL cj.apply(batch) on a peer: last-update-wins by origin commit
--             time, each entry in its own transaction stamped with the entry's
--             origin and commit time (pg_replication_origin_xact_setup), so the
--             row's commit timestamp on the peer is the origin's, as logical
--             replication's own apply does.

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'cj_owner') THEN
    CREATE ROLE cj_owner NOLOGIN;
  END IF;
END $$;

CREATE SCHEMA IF NOT EXISTS cj AUTHORIZATION cj_owner;

CREATE TABLE IF NOT EXISTS cj.meta (
  k text PRIMARY KEY,
  v text NOT NULL
);
INSERT INTO cj.meta VALUES ('schema_version', '1') ON CONFLICT (k) DO NOTHING;

-- Tables whose changes are journaled, with their primary-key columns.
CREATE TABLE IF NOT EXISTS cj.tracked (
  relid    regclass PRIMARY KEY,
  key_cols text[]   NOT NULL
);

CREATE SEQUENCE IF NOT EXISTS cj.seq;

CREATE TABLE IF NOT EXISTS cj.journal (
  relname        text        NOT NULL,  -- schema-qualified (cj.qname)
  key            jsonb       NOT NULL,  -- {"col": "text form", ...}
  row_image      jsonb,                 -- NULL: the row is deleted (delete marker)
  origin         text,                  -- node that wrote this version (set by settle)
  origin_ts      timestamptz,           -- that write's commit time (set by settle)
  change_lsn     pg_lsn      NOT NULL,  -- WAL insert position when the change was made
  xact           xid8        NOT NULL,  -- the writing transaction
  seq            bigint,                -- this journal's order once settled; a peer's watermark
  schema_version int         NOT NULL DEFAULT 1,
  PRIMARY KEY (relname, key)
);
CREATE INDEX IF NOT EXISTS journal_seq ON cj.journal (seq);

-- On a peer: how far it has applied each source's journal.
CREATE TABLE IF NOT EXISTS cj.watermark (
  source text   PRIMARY KEY,
  seq    bigint NOT NULL DEFAULT 0
);

-- The name this node journals its own writes under.
CREATE OR REPLACE FUNCTION cj.local_origin() RETURNS text
LANGUAGE sql STABLE AS $$
  SELECT coalesce((SELECT v FROM cj.meta WHERE k = 'local_origin'), current_database())
$$;

-- Origin name for a replication-origin id: 0 is this node; an origin this
-- journal's applier created ("cj_<node>") is that node; a Spock subscription's
-- origin is its provider node; anything else keeps its origin name.
CREATE OR REPLACE FUNCTION cj.origin_name(roident oid) RETURNS text
LANGUAGE plpgsql STABLE AS $$
DECLARE
  n text;
  p text;
BEGIN
  IF roident IS NULL OR roident = 0 THEN
    RETURN cj.local_origin();
  END IF;
  SELECT roname INTO n FROM pg_replication_origin WHERE pg_replication_origin.roident = origin_name.roident;
  IF n IS NULL THEN
    RETURN 'origin_' || roident;
  END IF;
  IF n LIKE 'cj\_%' THEN
    RETURN substr(n, 4);
  END IF;
  IF to_regclass('spock.subscription') IS NOT NULL THEN
    BEGIN
      EXECUTE 'SELECT nd.node_name FROM spock.subscription s JOIN spock.node nd ON nd.node_id = s.sub_origin
               WHERE s.sub_slot_name = $1'
        INTO p USING n;
    EXCEPTION WHEN undefined_column OR undefined_table THEN
      p := NULL;
    END;
    IF p IS NOT NULL THEN
      RETURN p;
    END IF;
  END IF;
  RETURN n;
END $$;

-- A table's name as the journal records it: always schema-qualified.
CREATE OR REPLACE FUNCTION cj.qname(rel regclass) RETURNS text
LANGUAGE sql STABLE AS $$
  SELECT format('%I.%I', n.nspname, c.relname)
    FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
   WHERE c.oid = rel
$$;

-- WHERE clause matching a row by its key, against alias t, key json in $1.
CREATE OR REPLACE FUNCTION cj.key_cond(rel regclass, key_cols text[]) RETURNS text
LANGUAGE sql STABLE AS $$
  SELECT string_agg(format('t.%I = ($1->>%L)::%s', c, c,
           format_type(a.atttypid, a.atttypmod)), ' AND ')
    FROM unnest(key_cols) c
    JOIN pg_attribute a ON a.attrelid = rel AND a.attname = c
$$;

-- The capture trigger.
CREATE OR REPLACE FUNCTION cj.on_change() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
  kc   text[];
  oldk jsonb;
  newk jsonb;
  img  jsonb;
BEGIN
  SELECT key_cols INTO kc FROM cj.tracked WHERE relid = TG_RELID;
  IF kc IS NULL THEN
    RETURN NULL;
  END IF;
  IF TG_OP IN ('UPDATE', 'DELETE') THEN
    img := to_jsonb(OLD);
    SELECT jsonb_object_agg(c, img->>c) INTO oldk FROM unnest(kc) c;
  END IF;
  IF TG_OP IN ('INSERT', 'UPDATE') THEN
    img := to_jsonb(NEW);
    SELECT jsonb_object_agg(c, img->>c) INTO newk FROM unnest(kc) c;
  END IF;
  IF oldk IS NOT NULL AND oldk IS DISTINCT FROM newk THEN
    PERFORM cj.put(format('%I.%I', TG_TABLE_SCHEMA, TG_TABLE_NAME), oldk, NULL);
  END IF;
  IF newk IS NOT NULL THEN
    PERFORM cj.put(format('%I.%I', TG_TABLE_SCHEMA, TG_TABLE_NAME), newk, img);
  END IF;
  RETURN NULL;
END $$;

CREATE OR REPLACE FUNCTION cj.put(relname text, key jsonb, img jsonb) RETURNS void
LANGUAGE sql AS $$
  INSERT INTO cj.journal (relname, key, row_image, change_lsn, xact)
  VALUES (relname, key, img, pg_current_wal_insert_lsn(), pg_current_xact_id())
  ON CONFLICT (relname, key) DO UPDATE
     SET row_image = excluded.row_image, change_lsn = excluded.change_lsn, xact = excluded.xact,
         origin = NULL, origin_ts = NULL, seq = NULL
$$;

-- Start journaling a table. It must have a primary key.
CREATE OR REPLACE FUNCTION cj.track(rel regclass) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
  cols text[];
BEGIN
  SELECT array_agg(a.attname::text ORDER BY array_position(i.indkey::int2[], a.attnum))
    INTO cols
    FROM pg_index i
    JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = ANY (i.indkey)
   WHERE i.indrelid = rel AND i.indisprimary;
  IF cols IS NULL THEN
    RAISE EXCEPTION 'cj.track: % has no primary key', rel;
  END IF;
  INSERT INTO cj.tracked VALUES (rel, cols)
    ON CONFLICT (relid) DO UPDATE SET key_cols = excluded.key_cols;
  EXECUTE format('DROP TRIGGER IF EXISTS cj_capture ON %s', rel);
  EXECUTE format('CREATE TRIGGER cj_capture AFTER INSERT OR UPDATE OR DELETE ON %s
                  FOR EACH ROW EXECUTE FUNCTION cj.on_change()', rel);
  EXECUTE format('ALTER TABLE %s ENABLE ALWAYS TRIGGER cj_capture', rel);
END $$;

-- Name this node's own writes. Run once per database after install.
CREATE OR REPLACE FUNCTION cj.start(local_origin text) RETURNS void
LANGUAGE sql AS $$
  INSERT INTO cj.meta VALUES ('local_origin', local_origin)
    ON CONFLICT (k) DO UPDATE SET v = excluded.v
$$;

-- Give committed, unsettled entries their order, origin and commit time, in
-- commit order. Entries of transactions still in progress wait for a later call.
CREATE OR REPLACE FUNCTION cj.settle() RETURNS bigint
LANGUAGE plpgsql AS $$
DECLARE
  r record;
  n bigint := 0;
BEGIN
  FOR r IN
    SELECT j.relname, j.key, c.timestamp AS ts, c.roident
      FROM cj.journal j,
           LATERAL pg_xact_commit_timestamp_origin(((j.xact::text::numeric % 4294967296)::bigint)::text::xid) c
     WHERE j.seq IS NULL AND pg_xact_status(j.xact) = 'committed'
     ORDER BY c.timestamp, j.xact
  LOOP
    IF r.ts IS NULL THEN
      RAISE EXCEPTION 'cj.settle: no commit timestamp for % % (track_commit_timestamp must be on)', r.relname, r.key;
    END IF;
    UPDATE cj.journal
       SET seq = nextval('cj.seq'), origin = cj.origin_name(r.roident), origin_ts = r.ts
     WHERE relname = r.relname AND key = r.key AND seq IS NULL;
    n := n + 1;
  END LOOP;
  -- an entry whose transaction aborted was rolled back with it; nothing to clean
  RETURN n;
END $$;

-- Entries after a watermark, in journal order.
CREATE OR REPLACE FUNCTION cj.changes_since(after_seq bigint, lim int DEFAULT 10000)
RETURNS SETOF cj.journal
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
  SELECT * FROM cj.journal WHERE seq IS NOT NULL AND seq > after_seq ORDER BY seq LIMIT lim
$$;

-- The same, as one JSON array, for a transport that moves text.
CREATE OR REPLACE FUNCTION cj.batch_since(after_seq bigint, lim int DEFAULT 10000) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
  SELECT coalesce(jsonb_agg(to_jsonb(j) ORDER BY j.seq), '[]') FROM cj.changes_since(after_seq, lim) j
$$;

-- Apply a batch from source's journal. Each entry is its own transaction,
-- stamped with the entry's origin and commit time, so last-update-wins here
-- and in logical replication afterwards sees the original write time. Foreign
-- keys are not checked during the batch (session_replication_role = replica,
-- as logical replication's apply runs): compaction can put a child's entry
-- before its parent's.
CREATE OR REPLACE PROCEDURE cj.apply(source text, batch jsonb)
LANGUAGE plpgsql AS $$
DECLARE
  e       jsonb;
  rel     regclass;
  kc      text[];
  cond    text;
  cur_ts  timestamptz;
  have    boolean;
  dead_ts timestamptz;
  ets     timestamptz;
  oname   text;
  cols    text;
  sets    text;
  prev_role text := current_setting('session_replication_role');
  applied int := 0;
  skipped int := 0;
BEGIN
  INSERT INTO cj.watermark (source) VALUES (source) ON CONFLICT DO NOTHING;
  PERFORM cj.settle();
  COMMIT;
  PERFORM set_config('session_replication_role', 'replica', false);
  FOR e IN SELECT x FROM jsonb_array_elements(batch) x ORDER BY (x->>'seq')::bigint LOOP
    rel := to_regclass(e->>'relname');
    ets := (e->>'origin_ts')::timestamptz;
    IF rel IS NULL OR e->>'origin' = cj.local_origin() THEN
      skipped := skipped + 1;
    ELSE
      SELECT key_cols INTO kc FROM cj.tracked WHERE relid = rel;
      IF kc IS NULL THEN
        SELECT array_agg(k ORDER BY k) INTO kc FROM jsonb_object_keys(e->'key') k;
      END IF;
      cond := cj.key_cond(rel, kc);
      have := false;
      cur_ts := NULL;
      EXECUTE format('SELECT true, pg_xact_commit_timestamp(t.xmin) FROM %s t WHERE %s', rel, cond)
        INTO have, cur_ts USING e->'key';
      have := coalesce(have, false);
      -- a delete this node recorded is newer than the entry: the row stays deleted
      SELECT origin_ts INTO dead_ts FROM cj.journal
       WHERE relname = cj.qname(rel) AND key = e->'key' AND row_image IS NULL AND origin_ts IS NOT NULL;
      IF (have AND cur_ts IS NOT NULL AND cur_ts >= ets)
         OR (NOT have AND dead_ts IS NOT NULL AND dead_ts >= ets)
         OR (NOT have AND e->'row_image' = 'null'::jsonb) THEN
        skipped := skipped + 1;
      ELSE
        oname := 'cj_' || (e->>'origin');
        IF NOT EXISTS (SELECT 1 FROM pg_replication_origin WHERE roname = oname) THEN
          PERFORM pg_replication_origin_create(oname);
        END IF;
        IF pg_replication_origin_session_is_setup() THEN
          PERFORM pg_replication_origin_session_reset();
        END IF;
        PERFORM pg_replication_origin_session_setup(oname);
        PERFORM pg_replication_origin_xact_setup((e->>'change_lsn')::pg_lsn, ets);
        IF e->'row_image' = 'null'::jsonb THEN
          EXECUTE format('DELETE FROM %s t WHERE %s', rel, cond) USING e->'key';
        ELSE
          SELECT string_agg(quote_ident(a.attname), ', ' ORDER BY a.attnum),
                 string_agg(format('%1$I = excluded.%1$I', a.attname), ', ' ORDER BY a.attnum)
                   FILTER (WHERE NOT a.attname = ANY (kc))
            INTO cols, sets
            FROM pg_attribute a
           WHERE a.attrelid = rel AND a.attnum > 0 AND NOT a.attisdropped AND a.attgenerated = '';
          EXECUTE format('INSERT INTO %1$s (%2$s) SELECT %2$s FROM jsonb_populate_record(NULL::%1$s, $1) '
                         'ON CONFLICT (%3$s) DO %4$s',
                         rel, cols,
                         (SELECT string_agg(quote_ident(c), ', ') FROM unnest(kc) c),
                         CASE WHEN sets IS NULL THEN 'NOTHING' ELSE 'UPDATE SET ' || sets END)
            USING e->'row_image';
        END IF;
        applied := applied + 1;
      END IF;
    END IF;
    UPDATE cj.watermark SET seq = greatest(seq, (e->>'seq')::bigint) WHERE watermark.source = apply.source;
    COMMIT;
  END LOOP;
  IF pg_replication_origin_session_is_setup() THEN
    PERFORM pg_replication_origin_session_reset();
  END IF;
  PERFORM set_config('session_replication_role', prev_role, false);
  RAISE NOTICE 'cj.apply from %: % applied, % skipped', source, applied, skipped;
END $$;

-- Let a role read batches from this journal, and nothing else: the role a
-- returning site connects as (the replication role). Run by the installer.
CREATE OR REPLACE FUNCTION cj.grant_reader(r name) RETURNS void
LANGUAGE plpgsql AS $$
BEGIN
  EXECUTE format('GRANT USAGE ON SCHEMA cj TO %I', r);
  EXECUTE format('GRANT EXECUTE ON FUNCTION cj.changes_since(bigint, int), cj.batch_since(bigint, int) TO %I', r);
END $$;

-- Drop delete markers older than the longest outage a peer must survive.
CREATE OR REPLACE FUNCTION cj.prune(keep interval) RETURNS bigint
LANGUAGE sql AS $$
  WITH d AS (DELETE FROM cj.journal WHERE row_image IS NULL AND origin_ts < now() - keep RETURNING 1)
  SELECT count(*) FROM d
$$;

-- Only the installer and cj_owner use this schema. The capture trigger runs as
-- cj_owner, so a role that may write a tracked table needs no grant here.
ALTER SCHEMA cj OWNER TO cj_owner;
DO $$
DECLARE
  r record;
BEGIN
  FOR r IN SELECT c.oid::regclass AS o, c.relkind FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'cj' AND c.relkind IN ('r', 'S', 'i') LOOP
    IF r.relkind <> 'i' THEN
      EXECUTE format('ALTER %s %s OWNER TO cj_owner', CASE r.relkind WHEN 'S' THEN 'SEQUENCE' ELSE 'TABLE' END, r.o);
    END IF;
  END LOOP;
  FOR r IN SELECT p.oid::regprocedure AS f, p.prokind FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
            WHERE n.nspname = 'cj' LOOP
    EXECUTE format('ALTER %s %s OWNER TO cj_owner', CASE r.prokind WHEN 'p' THEN 'PROCEDURE' ELSE 'FUNCTION' END, r.f);
  END LOOP;
END $$;
REVOKE ALL ON SCHEMA cj FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA cj FROM PUBLIC;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA cj FROM PUBLIC;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA cj FROM PUBLIC;
REVOKE ALL ON ALL PROCEDURES IN SCHEMA cj FROM PUBLIC;
