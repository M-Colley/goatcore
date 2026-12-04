#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Three tests the change journal depends on, on two PostgreSQL + Spock nodes in
# containers. Nothing outside this directory is used.
#
#   IMAGE   a PostgreSQL 16 image with Spock 5 (required), started as
#           `postgres -c config_file=/etc/postgresql/postgresql.conf` with
#           wal_level=logical and track_commit_timestamp=on
#   DOCKER  container CLI (default: docker, else podman)
#   KEEP=1  leave the containers up
#
# 1 origin-time   an entry applied with origin commit time T keeps T as the
#                 row's commit time; it loses to a newer local write and wins
#                 over an older one; and Spock's last-update-wins, applying a
#                 change from a peer afterwards, compares against T.
# 2 handoff       a subscription whose slot was lost is dropped; the node
#                 catches up from the peer's journal while the peer keeps
#                 writing; the subscription is recreated; after a sync_event
#                 both nodes hold exactly the same rows.
# 3 compaction    delete-then-reinsert, a parent and child inserted in one
#                 transaction, and a child deleted before its parent, reach a
#                 fresh peer intact through a compacted journal.
#
# 4 privileges    a login with no grant on schema cj can neither read the
#                 journal nor call its functions, and its writes to a tracked
#                 table it may write are still journaled; a role given
#                 cj.grant_reader reads batches and can do nothing else.
#
# Exit 0 when all four pass.
set -uo pipefail
cd "$(dirname "$0")" || exit 2
IMAGE="${IMAGE:?set IMAGE to a PostgreSQL 16 + Spock image}"
DOCKER="${DOCKER:-$(command -v docker >/dev/null && docker info >/dev/null 2>&1 && echo docker || echo podman)}"
PFX="cjt"; NET="cjt-net"; PW="cjtest"
SQL="$(cd .. && pwd)/sql/change_journal.sql"
fail=0

q() { "$DOCKER" exec "$PFX-$1" psql -U postgres -d "$2" -v ON_ERROR_STOP=1 -tAXq -c "$3"; }
qf() { "$DOCKER" exec -i "$PFX-$1" psql -U postgres -d "$2" -v ON_ERROR_STOP=1 -tAXq; }
say() { printf '%s\n' "$*"; }
check() { # check <name> <condition-description> <got> <want>
  if [[ "$3" == "$4" ]]; then say "  ok   $1: $2"; else say "  FAIL $1: $2 (got '$3', want '$4')"; fail=1; fi
}

down() { "$DOCKER" rm -fv "$PFX-a" "$PFX-b" >/dev/null 2>&1; "$DOCKER" network rm "$NET" >/dev/null 2>&1; true; }
up() {
  down
  "$DOCKER" network create "$NET" >/dev/null
  for s in a b; do
    "$DOCKER" run -d --name "$PFX-$s" --network "$NET" -e POSTGRES_PASSWORD="$PW" "$IMAGE" \
      postgres -c config_file=/etc/postgresql/postgresql.conf >/dev/null
  done
  for s in a b; do
    for _ in $(seq 1 90); do "$DOCKER" exec "$PFX-$s" pg_isready -h 127.0.0.1 -U postgres >/dev/null 2>&1 && break; sleep 2; done
    q "$s" postgres "CREATE ROLE replicator WITH LOGIN SUPERUSER PASSWORD '$PW';"
    "$DOCKER" exec --user root "$PFX-$s" bash -c "echo 'host all replicator 0.0.0.0/0 scram-sha-256' >> /etc/postgresql/pg_hba.conf"
    q "$s" postgres "SELECT pg_reload_conf();" >/dev/null
    for db in app cmp; do
      q "$s" postgres "CREATE DATABASE $db;"
      q "$s" "$db" "CREATE EXTENSION IF NOT EXISTS spock;"
      qf "$s" "$db" < "$SQL"
      q "$s" "$db" "SELECT cj.start('node_$s');" >/dev/null
    done
  done
}

pull() { # pull <from> <to> <db>: one catch-up round, by watermark
  local wm batch
  q "$1" "$3" "SELECT cj.settle();" >/dev/null
  wm=$(q "$2" "$3" "SELECT coalesce((SELECT seq FROM cj.watermark WHERE source='node_$1'),0);")
  batch=$(q "$1" "$3" "SELECT cj.batch_since($wm, 100000);")
  printf "CALL cj.apply('node_%s', %s);\n" "$1" "\$cj\$$batch\$cj\$::jsonb" | qf "$2" "$3" >/dev/null
}

spock_pair() { # spock_pair <db> <table...>: both directions, default repset
  local db=$1; shift
  for s in a b; do
    q "$s" "$db" "SELECT spock.node_create('node_$s', 'host=$PFX-$s dbname=$db user=replicator password=$PW');" >/dev/null
    for t in "$@"; do q "$s" "$db" "SELECT spock.repset_add_table('default', '$t');" >/dev/null; done
  done
  sub "$db" a b; sub "$db" b a
}
sub() { # sub <db> <provider> <subscriber>
  q "$3" "$1" "SELECT spock.sub_create(subscription_name := 'sub_$2_to_$3',
      provider_dsn := 'host=$PFX-$2 dbname=$1 user=replicator password=$PW',
      replication_sets := ARRAY['default'], synchronize_data := false,
      forward_origins := ARRAY[]::text[]);" >/dev/null
  for _ in $(seq 1 60); do
    [[ "$(q "$3" "$1" "SELECT status FROM spock.sub_show_status() WHERE subscription_name='sub_$2_to_$3';")" == replicating ]] && return 0
    sleep 1
  done
  say "  FAIL sub_$2_to_$3 never reached replicating"; fail=1
}
synced() { # synced <db> <provider> <subscriber>: wait until the stream has delivered everything
  local l; l=$(q "$2" "$1" "SELECT spock.sync_event();")
  q "$3" "$1" "CALL spock.wait_for_sync_event(true, 'node_$2', '$l'::pg_lsn, 120);" >/dev/null
}

test_origin_time() {
  say "1 origin-time"
  for s in a b; do q "$s" app "CREATE TABLE t (id int PRIMARY KEY, v text);" ; q "$s" app "SELECT cj.track('t');" >/dev/null; done
  spock_pair app t
  q a app "INSERT INTO t VALUES (1,'a'),(2,'a'),(3,'a');"
  synced app a b

  # (a) the applier's own last-update-wins, against a local write on b
  q b app "UPDATE t SET v='local' WHERE id=1;"
  local tl; tl=$(q b app "SELECT pg_xact_commit_timestamp(xmin) FROM t WHERE id=1;")
  local old new
  old=$(q b app "SELECT jsonb_build_array(jsonb_build_object('relname','t','key',jsonb_build_object('id','1'),
        'row_image',jsonb_build_object('id',1,'v','journal-old'),'origin','node_c',
        'origin_ts',('$tl'::timestamptz - interval '1 hour'),'change_lsn','0/1','seq',1));")
  printf "CALL cj.apply('node_c', \$j\$%s\$j\$::jsonb);\n" "$old" | qf b app >/dev/null
  check origin-time "older entry loses to a newer local write" "$(q b app "SELECT v FROM t WHERE id=1;")" local
  new=$(q b app "SELECT jsonb_build_array(jsonb_build_object('relname','t','key',jsonb_build_object('id','1'),
        'row_image',jsonb_build_object('id',1,'v','journal-new'),'origin','node_c',
        'origin_ts',('$tl'::timestamptz + interval '1 second'),'change_lsn','0/2','seq',2));")
  printf "CALL cj.apply('node_c', \$j\$%s\$j\$::jsonb);\n" "$new" | qf b app >/dev/null
  check origin-time "newer entry wins over an older local write" "$(q b app "SELECT v FROM t WHERE id=1;")" journal-new
  check origin-time "the row's commit time on b is the entry's origin time" \
    "$(q b app "SELECT pg_xact_commit_timestamp(xmin) = ('$tl'::timestamptz + interval '1 second') FROM t WHERE id=1;")" t
  check origin-time "the row's commit origin on b is the entry's origin" \
    "$(q b app "SELECT r.roname FROM t, pg_xact_commit_timestamp_origin(t.xmin) c JOIN pg_replication_origin r ON r.roident=c.roident WHERE id=1;")" cj_node_c

  # (b) Spock's last-update-wins on b, for a change from a arriving after a journal entry
  q b app "SELECT spock.sub_disable('sub_a_to_b', immediate := true);" >/dev/null
  q a app "UPDATE t SET v='from-a' WHERE id IN (2,3);"
  local ta; ta=$(q a app "SELECT pg_xact_commit_timestamp(xmin) FROM t WHERE id=2;")
  local batch
  batch=$(q b app "SELECT jsonb_build_array(
      jsonb_build_object('relname','t','key',jsonb_build_object('id','2'),'row_image',jsonb_build_object('id',2,'v','journal-newer'),
        'origin','node_c','origin_ts',('$ta'::timestamptz + interval '10 seconds'),'change_lsn','0/3','seq',3),
      jsonb_build_object('relname','t','key',jsonb_build_object('id','3'),'row_image',jsonb_build_object('id',3,'v','journal-older'),
        'origin','node_c','origin_ts',('$ta'::timestamptz - interval '10 seconds'),'change_lsn','0/4','seq',4));")
  printf "CALL cj.apply('node_c', \$j\$%s\$j\$::jsonb);\n" "$batch" | qf b app >/dev/null
  q b app "SELECT spock.sub_enable('sub_a_to_b', immediate := true);" >/dev/null
  for _ in $(seq 1 60); do [[ "$(q b app "SELECT status FROM spock.sub_show_status() WHERE subscription_name='sub_a_to_b';")" == replicating ]] && break; sleep 1; done
  synced app a b
  check origin-time "Spock keeps the journal row stamped newer than a's change" "$(q b app "SELECT v FROM t WHERE id=2;")" journal-newer
  check origin-time "Spock applies a's change over the journal row stamped older" "$(q b app "SELECT v FROM t WHERE id=3;")" from-a
  say "  spock.resolutions on b: $(q b app "SELECT count(*) FROM spock.resolutions;" 2>/dev/null || echo n/a); exception_log: $(q b app "SELECT count(*) FROM spock.exception_log;" 2>/dev/null || echo n/a)"
}

test_handoff() {
  say "2 handoff"
  for s in a b; do q "$s" app "CREATE TABLE t2 (id bigint PRIMARY KEY, src text, v int);"; q "$s" app "SELECT cj.track('t2');" >/dev/null; done
  for s in a b; do q "$s" app "SELECT spock.repset_add_table('default', 't2');" >/dev/null; done
  q a app "INSERT INTO t2 SELECT g, 'a', g FROM generate_series(1,100) g;"
  synced app a b
  # the slot a keeps for b is lost: drop the subscription (and with it the slot)
  q b app "SELECT spock.sub_drop('sub_a_to_b');" >/dev/null
  check handoff "a keeps no Spock slot for b" "$(q a app "SELECT count(*) FROM pg_replication_slots WHERE plugin='spock_output';")" 0
  q a app "INSERT INTO t2 SELECT g, 'a', g FROM generate_series(101,400) g;"
  q a app "UPDATE t2 SET v = v + 1000 WHERE id BETWEEN 50 AND 80;"
  q a app "DELETE FROM t2 WHERE id BETWEEN 90 AND 95;"
  q b app "INSERT INTO t2 SELECT g, 'b', g FROM generate_series(100001,100050) g;"
  # a keeps writing through the handoff
  ( for i in $(seq 1001 1300); do q a app "INSERT INTO t2 VALUES ($i,'a',$i);"; done ) &
  local writer=$!
  sleep 1
  sub app a b                              # new slot at a's current position
  q a app "SELECT cj.settle();" >/dev/null   # journal covers everything committed up to now
  pull a b app
  wait "$writer"
  q a app "SELECT cj.settle();" >/dev/null
  pull a b app                             # entries the stream also carried are skipped by origin time
  synced app a b; synced app b a
  local da db_
  da=$(q a app "SELECT md5(string_agg(id||':'||src||':'||v, ',' ORDER BY id)) || ' ' || count(*) FROM t2;")
  db_=$(q b app "SELECT md5(string_agg(id||':'||src||':'||v, ',' ORDER BY id)) || ' ' || count(*) FROM t2;")
  check handoff "a and b hold identical rows (md5 count)" "$db_" "$da"
  check handoff "row count is 400-6+300+50" "${da##* }" 744
  say "  exception_log on b: $(q b app "SELECT count(*) FROM spock.exception_log;" 2>/dev/null || echo n/a)"
}

test_compaction() {
  say "3 compaction"
  for s in a b; do
    q "$s" cmp "CREATE TABLE x (k int PRIMARY KEY, v text);
                CREATE TABLE parent (id int PRIMARY KEY, v text);
                CREATE TABLE child (id int PRIMARY KEY, parent_id int NOT NULL REFERENCES parent(id), v text);"
    for t in x parent child; do q "$s" cmp "SELECT cj.track('$t');" >/dev/null; done
  done
  # b holds an older copy of what a will delete
  q b cmp "INSERT INTO parent VALUES (20,'old'); INSERT INTO child VALUES (200,20,'old'); INSERT INTO x VALUES (2,'old');"
  sleep 1
  q a cmp "INSERT INTO x VALUES (1,'a'), (2,'two');"
  q a cmp "DELETE FROM x WHERE k=1;"
  q a cmp "INSERT INTO x VALUES (1,'b');"                       # delete then reinsert
  q a cmp "DELETE FROM x WHERE k=2;"                            # a delete marker
  q a cmp "BEGIN; INSERT INTO parent VALUES (10,'p'); INSERT INTO child VALUES (100,10,'c'); COMMIT;"
  q a cmp "INSERT INTO parent VALUES (20,'p2'); INSERT INTO child VALUES (200,20,'c2');"
  q a cmp "DELETE FROM child WHERE id=200;"                      # child before parent
  q a cmp "DELETE FROM parent WHERE id=20;"
  q a cmp "UPDATE parent SET v='p-later' WHERE id=10;"           # parent now after its child in journal order
  q a cmp "SELECT cj.settle();" >/dev/null
  check compaction "journal holds one entry per key (x:2, parent:2, child:2)" \
    "$(q a cmp "SELECT string_agg(relname||':'||n, ',' ORDER BY relname) FROM (SELECT relname, count(*) n FROM cj.journal GROUP BY 1) s;")" "public.child:2,public.parent:2,public.x:2"
  check compaction "child 100 precedes parent 10 in journal order" \
    "$(q a cmp "SELECT (SELECT seq FROM cj.journal WHERE relname='public.child' AND key->>'id'='100') < (SELECT seq FROM cj.journal WHERE relname='public.parent' AND key->>'id'='10');")" t
  pull a b cmp
  for t in x parent child; do
    check compaction "$t identical on a and b" \
      "$(q b cmp "SELECT coalesce(md5(string_agg(to_jsonb(s)::text, ',' ORDER BY 1)),'empty') FROM $t s;")" \
      "$(q a cmp "SELECT coalesce(md5(string_agg(to_jsonb(s)::text, ',' ORDER BY 1)),'empty') FROM $t s;")"
  done
  check compaction "no orphan child on b" "$(q b cmp "SELECT count(*) FROM child c LEFT JOIN parent p ON p.id=c.parent_id WHERE p.id IS NULL;")" 0
  check compaction "x on b" "$(q b cmp "SELECT string_agg(k||'='||v, ',' ORDER BY k) FROM x;")" "1=b"
}

test_privileges() {
  say "4 privileges"
  q a cmp "CREATE TABLE pub (id int PRIMARY KEY, v text); SELECT cj.track('pub');" >/dev/null
  q a cmp "CREATE ROLE plain LOGIN PASSWORD 'p'; GRANT USAGE ON SCHEMA public TO plain; GRANT INSERT, SELECT ON pub TO plain;"
  pq() { "$DOCKER" exec -e PGPASSWORD=p "$PFX-a" psql -h 127.0.0.1 -U plain -d cmp -tAXq -c "$1" 2>&1; }
  "$DOCKER" exec --user root "$PFX-a" bash -c "echo 'host cmp plain 127.0.0.1/32 scram-sha-256' >> /etc/postgresql/pg_hba.conf"
  q a postgres "SELECT pg_reload_conf();" >/dev/null
  check privileges "plain cannot read the journal" "$(pq "SELECT count(*) FROM cj.journal;" | grep -c 'permission denied')" 1
  check privileges "plain cannot call cj.put" "$(pq "SELECT cj.put('pub', '{\"id\":\"9\"}', '{}');" | grep -c 'permission denied')" 1
  check privileges "plain cannot call cj.apply" "$(pq "CALL cj.apply('x', '[]');" | grep -c 'permission denied')" 1
  check privileges "plain's insert into a tracked table succeeds" "$(pq "INSERT INTO pub VALUES (1,'x'); SELECT count(*) FROM pub;")" 1
  check privileges "and is journaled" "$(q a cmp "SELECT count(*) FROM cj.journal WHERE relname='public.pub';")" 1
  q a cmp "CREATE ROLE reader LOGIN PASSWORD 'r'; SELECT cj.grant_reader('reader');" >/dev/null
  "$DOCKER" exec --user root "$PFX-a" bash -c "echo 'host cmp reader 127.0.0.1/32 scram-sha-256' >> /etc/postgresql/pg_hba.conf"
  q a postgres "SELECT pg_reload_conf();" >/dev/null
  rq() { "$DOCKER" exec -e PGPASSWORD=r "$PFX-a" psql -h 127.0.0.1 -U reader -d cmp -tAXq -c "$1" 2>&1; }
  check privileges "a reader granted by cj.grant_reader reads a batch" "$(rq "SELECT jsonb_array_length(cj.batch_since(0, 100)) > 0;")" t
  check privileges "and reads changes_since" "$(rq "SELECT count(*) > 0 FROM cj.changes_since(0, 100);")" t
  check privileges "a reader cannot call cj.put" "$(rq "SELECT cj.put('public.pub', '{}', '{}');" | grep -c 'permission denied')" 1
  check privileges "a reader cannot call cj.apply" "$(rq "CALL cj.apply('x', '[]');" | grep -c 'permission denied')" 1
  check privileges "a reader cannot read cj.journal directly" "$(rq "SELECT count(*) FROM cj.journal;" | grep -c 'permission denied')" 1
  check privileges "schema cj and its objects grant nothing to PUBLIC" \
    "$(q a cmp "SELECT count(*) FROM (
        SELECT nspacl a FROM pg_namespace WHERE nspname = 'cj'
        UNION ALL SELECT p.proacl FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = 'cj'
        UNION ALL SELECT c.relacl FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                   WHERE n.nspname = 'cj' AND c.relkind IN ('r','S')) s
        WHERE a IS NULL OR 0 IN (SELECT (aclexplode(a)).grantee);")" 0
}

up
say "image: $IMAGE"
say "date:  $(date -u +%FT%TZ)"
test_origin_time
test_handoff
test_compaction
test_privileges
[[ "${KEEP:-0}" == 1 ]] || down
if [[ $fail == 0 ]]; then say "ALL PASS"; else say "FAILED"; fi
exit $fail
