-- sever-list.sql — after a sever, the rows of this database whose current
-- version the severed site committed since a stated time (ADR 1205 D11).
--
-- Run at the hub, once per Spock database, in a read-only session:
--   PGOPTIONS='-c default_transaction_read_only=on -c search_path=pg_catalog,pg_temp' \
--   psql -X -At -F "$(printf '\t')" -v ON_ERROR_STOP=1 -d <db> \
--        -v node=<severed site> -v since=<timestamptz> -f sever-list.sql
--
-- The severed site's Spock node is named <site> in netbird and <site>_<db>
-- in kratos and hydra (ory-narrow-repset), matched exactly as the hub
-- directives applier matches it: never a prefix (<site>_a_<db> is another
-- node). Spock's apply stamps each applied commit with the sending node's
-- node_id as its replication origin, kept with the commit timestamp
-- (track_commit_timestamp = on); a row's current version is the one its xmin
-- names. Every table of a replication set is read.
--
-- One line per finding, tab-separated:
--   row      <db> <table> <primary key as JSON, or {"ctid": ...}> <committed at>
--   unknown  <db> <table> <rows whose commit origin cannot be read>
--   nonode   <db> <severed site>      (no Spock node of that site here)
--   done     <db> <tables read>       (last line: the database was read whole)
-- Only rows that still exist are listed: a delete, or a version later
-- overwritten, shows only in spock.exception_log and the drift watch.

SELECT CASE WHEN :'since'::timestamptz IS NULL THEN 1 END AS since_must_be_a_time \gset sever_list_

SELECT CASE
         WHEN NOT EXISTS (SELECT 1 FROM spock.node n WHERE n.node_name IN (:'node', :'node' || '_' || current_database()))
         THEN format('SELECT %L, current_database(), %L', 'nonode', :'node')
       END
 WHERE NOT EXISTS (SELECT 1 FROM spock.node n WHERE n.node_name IN (:'node', :'node' || '_' || current_database())) \gexec

WITH sev AS (
  SELECT array_agg(n.node_id) AS ids
    FROM spock.node n
   WHERE n.node_name IN (:'node', :'node' || '_' || current_database())
), tabs AS (
  SELECT DISTINCT rt.set_reloid::oid AS rel FROM spock.replication_set_table rt
), keyed AS (
  SELECT t.rel,
         (SELECT 'json_build_object(' || string_agg(format('%L, r.%I', a.attname, a.attname), ', ' ORDER BY k.ord) || ')'
            FROM pg_index i
            CROSS JOIN LATERAL unnest(i.indkey) WITH ORDINALITY AS k(attnum, ord)
            JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = k.attnum
           WHERE i.indrelid = t.rel AND i.indisprimary) AS pk
    FROM tabs t
)
SELECT format(
         'SELECT %L, current_database(), %L, (%s)::text, o.timestamp '
         '  FROM %s r, LATERAL pg_xact_commit_timestamp_origin(r.xmin) o '
         ' WHERE o.roident = ANY (%L::oid[]) AND o.timestamp >= %L::timestamptz '
         'UNION ALL '
         'SELECT %L, current_database(), %L, count(*)::text, NULL '
         '  FROM %s r, LATERAL pg_xact_commit_timestamp_origin(r.xmin) o '
         ' WHERE o.timestamp IS NULL HAVING count(*) > 0',
         'row', k.rel::regclass::text,
         coalesce(k.pk, 'json_build_object(''ctid'', r.ctid::text)'),
         k.rel::regclass, s.ids, :'since',
         'unknown', k.rel::regclass::text, k.rel::regclass)
  FROM keyed k, sev s
 WHERE s.ids IS NOT NULL
 ORDER BY k.rel::regclass::text \gexec

SELECT 'done', current_database(), count(DISTINCT set_reloid) FROM spock.replication_set_table;
