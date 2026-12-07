#!/usr/bin/env bash
# shellcheck disable=SC2329  # the predicates run through wait_for
# spock-reseed.py catches a site up from the founder's change journal
# (ADR 1290, ops/postgres/change-journal) instead of copying its tables again,
# on two postgres-spock containers.
#
# A is the founder, B joins it; they replicate nets, parent and child (child
# references parent) both ways. Both run the change journal; A's journal tracks
# parent and child, not nets. B is cut off. While it is away A writes 20
# parents with a child each, changes a parent, deletes a parent (its child
# goes with it) and writes a second net. A then writes WAL into a table it does
# not replicate until its slot for B reads wal_status = lost (CAP, 64MB by
# default). B returns and is rebuilt from A with the helper's eight steps.
#
# Exit 0 when:
#   1  the reseed step applies A's journal on B and copies only nets, the
#      table the journal does not track; parent and child are left alone, the
#      same as A's;
#   2  the converged step passes: both sites hold the same rows in all three
#      tables, the deleted parent and its child are on neither, and the
#      changed parent reads A's version on B;
#   3  the synced step applied the journal once more;
#   4  a write on A after the rebuild reaches B through Spock.
# 1 otherwise.
#
#   IMAGE   postgres-spock image (required)
#   HELPER  ops/scripts/spock-reseed.py (default: the one in this checkout)
#   CAP     max_slot_wal_keep_size on both sites (default 64MB)
#   OUT     a folder for each step's output (default: a new temporary folder)
#   KEEP=1  leave the containers up
# Linux Docker only, as every multi-site test in this directory.
set -euo pipefail
cd "$(dirname "$0")"
IMAGE="${IMAGE:?set IMAGE to a postgres-spock image}"
HELPER="${HELPER:-$(cd ../../../../scripts && pwd)/spock-reseed.py}"
SQL="$(cd ../../../change-journal/sql && pwd)/change_journal.sql"
CAP="${CAP:-64MB}"
PFX="cjrs-$$"
NET="$PFX-net"
PW="test-only-$$"
DB=netbird
OUT="${OUT:-$(mktemp -d)}"
mkdir -p "$OUT"
mkdir -p "$OUT"
mkdir -p "$OUT"
ok=1

q() { docker exec "$PFX-$1" psql -U postgres -d "$2" -v ON_ERROR_STOP=1 -tAXq -c "$3"; }
psql_of() { echo "docker exec -i $PFX-$1 psql -U postgres"; }
pass() { echo "PASS  $1"; }
fail() { echo "FAIL  $1"; ok=0; }
cleanup() { [[ "${KEEP:-0}" == 1 ]] && return; docker rm -fv "$PFX-a" "$PFX-b" >/dev/null 2>&1 || true; docker network rm "$NET" >/dev/null 2>&1 || true; }
trap cleanup EXIT
wait_for() { local n=$1; shift; for _ in $(seq 1 "$n"); do "$@" >/dev/null 2>&1 && return 0; sleep 1; done; return 1; }
ready() { docker exec "$PFX-$1" pg_isready -h 127.0.0.1 -U postgres >/dev/null 2>&1 && q "$1" postgres "SELECT 1;" >/dev/null 2>&1; }
init_done() { docker logs "$PFX-$1" 2>&1 | grep -q "PostgreSQL init process complete; ready for start up"; }
steady() { init_done "$1" || return 1; for _ in 1 2 3; do ready "$1" || return 1; sleep 1; done; }
sum_of() { q "$1" "$DB" "SELECT count(*) || ' ' || coalesce(md5(string_agg(md5(x::text), ',' ORDER BY md5(x::text))), '') FROM $2 x;"; }
# One step of the helper for B; an --accept it asks for is given once.
step() { # step <step> [extra args...]
  local st="$1" rc=0 digest
  shift
  python3 "$HELPER" "$st" --node-psql "$(psql_of b)" --site-psql "$(psql_of a)" --journal "$OUT/b-journal.json" --wait 300 "$@" > "$OUT/b-$st.txt" 2>&1 || rc=$?
  if [[ "$rc" == 1 ]]; then
    digest="$(grep -o -- '--accept [0-9a-f]\{64\}' "$OUT/b-$st.txt" | tail -1 | cut -d' ' -f2)"
    if [[ -n "$digest" ]]; then
      rc=0
      python3 "$HELPER" "$st" --node-psql "$(psql_of b)" --site-psql "$(psql_of a)" --journal "$OUT/b-journal.json" --wait 300 --accept "$digest" "$@" > "$OUT/b-$st.txt" 2>&1 || rc=$?
    fi
  fi
  sed "s/^/  b $st: /" "$OUT/b-$st.txt"
  echo "b step $st: exit $rc"
  return "$rc"
}

docker network create "$NET" >/dev/null
for s in a b; do
  docker run -d --name "$PFX-$s" --network "$NET" -e POSTGRES_PASSWORD="$PW" "$IMAGE" \
    postgres -c config_file=/etc/postgresql/postgresql.conf -c cluster_name="site_$s" \
    -c max_slot_wal_keep_size="$CAP" -c max_wal_size="$CAP" -c min_wal_size=32MB >/dev/null
done
for s in a b; do wait_for 240 steady "$s" || { echo "FAIL: $s never started"; exit 1; }; done
for s in a b; do
  q "$s" postgres "CREATE ROLE replicator WITH SUPERUSER REPLICATION LOGIN PASSWORD '$PW';"
  docker exec --user root "$PFX-$s" bash -c "echo 'host all replicator 0.0.0.0/0 scram-sha-256' >> /etc/postgresql/pg_hba.conf"
  q "$s" postgres "SELECT pg_reload_conf();" >/dev/null
  [[ "$(q "$s" postgres "SELECT count(*) FROM pg_database WHERE datname = '$DB';")" == 1 ]] || q "$s" postgres "CREATE DATABASE $DB;"
  q "$s" "$DB" "CREATE EXTENSION IF NOT EXISTS spock;"
  q "$s" "$DB" "CREATE TABLE nets (id int PRIMARY KEY, v text NOT NULL);
                CREATE TABLE parent (id uuid PRIMARY KEY DEFAULT gen_random_uuid(), site text NOT NULL, v text NOT NULL);
                CREATE TABLE child (id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
                                    parent_id uuid NOT NULL REFERENCES parent(id) ON DELETE CASCADE, v text NOT NULL);
                CREATE TABLE load (id bigserial PRIMARY KEY, pad text NOT NULL);"
  q "$s" "$DB" "SELECT spock.node_create('zagros_$s', 'host=$PFX-$s dbname=$DB user=replicator password=$PW');" >/dev/null
  q "$s" "$DB" "SELECT spock.repset_add_table('default', t) FROM unnest(ARRAY['nets', 'parent', 'child']) t;" >/dev/null
  docker exec -i "$PFX-$s" psql -U postgres -d "$DB" -v ON_ERROR_STOP=1 -q -c "SET client_min_messages = warning;" -f - < "$SQL"
  q "$s" "$DB" "SELECT cj.start('zagros_$s'); SELECT cj.track('public.parent'); SELECT cj.track('public.child');" >/dev/null
done
for pair in "a b" "b a"; do
  read -r prov sub <<<"$pair"
  q "$sub" "$DB" "SELECT spock.sub_create(subscription_name := 'sub_${prov}_to_${sub}',
      provider_dsn := 'host=$PFX-$prov dbname=$DB user=replicator password=$PW',
      replication_sets := ARRAY['default'], synchronize_data := false, forward_origins := ARRAY[]::text[]);" >/dev/null
done
replicating() { [[ "$(q "$1" "$DB" "SELECT count(*) FROM spock.sub_show_status() WHERE status = 'replicating';")" == 1 ]]; }
if ! { wait_for 90 replicating a && wait_for 90 replicating b; }; then echo "FAIL: the subscriptions never replicated"; exit 1; fi
q a "$DB" "INSERT INTO nets VALUES (1, 'one');
           INSERT INTO parent (site, v) SELECT 'seed', g::text FROM generate_series(1, 30) g;
           INSERT INTO child (parent_id, v) SELECT id, 'seed' FROM parent;"
seeded() { [[ "$(q b "$DB" "SELECT count(*) FROM child;")" == 30 ]]; }
wait_for 60 seeded || { echo "FAIL: B never took the seed rows"; exit 1; }

# B leaves and restarts, so no connection carries a write across the cut.
docker network disconnect "$NET" "$PFX-b"
docker restart "$PFX-b" >/dev/null
wait_for 120 ready b || { echo "FAIL: B did not come back"; exit 1; }
CHANGED="$(q a "$DB" "SELECT id FROM parent ORDER BY id LIMIT 1;")"
DELETED="$(q a "$DB" "SELECT id FROM parent ORDER BY id DESC LIMIT 1;")"
q a "$DB" "INSERT INTO parent (site, v) SELECT 'gap', g::text FROM generate_series(1, 20) g;
           INSERT INTO child (parent_id, v) SELECT id, 'gap' FROM parent WHERE site = 'gap';
           UPDATE parent SET v = 'changed at a' WHERE id = '$CHANGED';
           DELETE FROM parent WHERE id = '$DELETED';
           INSERT INTO nets VALUES (2, 'two');"
lost() { [[ "$(q a postgres "SELECT coalesce(wal_status, '') FROM pg_replication_slots WHERE slot_name = 'spk_${DB}_zagros_a_sub_a_to_b';")" == lost ]]; }
rounds=0
until lost; do
  rounds=$((rounds + 1))
  [[ "$rounds" -le 60 ]] || { echo "FAIL: A's slot for B was not lost after 60 rounds of WAL"; exit 1; }
  q a "$DB" "INSERT INTO load (pad) SELECT (SELECT string_agg(md5(random()::text || g::text || i::text), '') FROM generate_series(1, 256) i) FROM generate_series(1, 2000) g;"
  q a postgres "CHECKPOINT;"
done
echo "A's slot for B lost after $rounds rounds of WAL"
docker network connect "$NET" "$PFX-b"

converged=1
for st in lost caught-up export size reseed synced replay converged; do
  step "$st" || { fail "B's $st step"; break; }
  [[ "$st" != converged ]] || converged=0
done

R="$OUT/b-reseed.txt"
if grep -q "the founder's journal applied from" "$R" && grep -q "does not track public.nets" "$R" \
   && grep -q "sub_a_to_b: 1 tables copied again from the founder; 2 left alone, the same as the founder's: public.child, public.parent" "$R"; then
  pass "1 the reseed step applied A's journal and copied only nets, which the journal does not track"
else fail "1 the reseed step did not take the journal path as expected (see above)"; fi
same=1
for t in nets parent child; do [[ "$(sum_of a "$t")" == "$(sum_of b "$t")" ]] || same=0; done
if [[ "$same" == 1 && "$(q b "$DB" "SELECT count(*) FROM parent WHERE id = '$DELETED';")" == 0 \
      && "$(q b "$DB" "SELECT count(*) FROM child WHERE parent_id = '$DELETED';")" == 0 \
      && "$(q b "$DB" "SELECT v FROM parent WHERE id = '$CHANGED';")" == "changed at a" \
      && "$(q b "$DB" "SELECT count(*) FROM parent;")" == 49 && "$converged" == 0 ]]; then
  pass "2 converged: the same rows on both sites; the deleted parent and its child on neither; the change is A's"
else fail "2 not converged: nets $(sum_of a nets)/$(sum_of b nets), parent $(sum_of a parent)/$(sum_of b parent), child $(sum_of a child)/$(sum_of b child)"; fi
if grep -q "^synced: $DB: the founder's journal applied" "$OUT/b-synced.txt" 2>/dev/null; then pass "3 the synced step applied the journal once more"; else fail "3 the synced step did not apply the journal"; fi
q a "$DB" "INSERT INTO parent (site, v) VALUES ('after', 'x');"
after() { [[ "$(q b "$DB" "SELECT count(*) FROM parent WHERE site = 'after';")" == 1 ]]; }
if wait_for 60 after; then pass "4 a write on A after the rebuild reaches B"; else fail "4 B never took A's write after the rebuild"; fi

[[ "$ok" == 1 ]] && { echo "journal-catch-up: PASS"; exit 0; }
echo "journal-catch-up: FAIL (outputs in $OUT)"; exit 1
