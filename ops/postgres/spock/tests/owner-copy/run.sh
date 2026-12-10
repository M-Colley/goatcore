#!/usr/bin/env bash
# spock-reseed's owner copy (--copy-as owner) on two postgres-spock sites that
# carry the platform-admin guard (ops/postgres/spock/hub-authority/kratos.sql).
#
# A is the hub. Both sites hold identities in kratos and subscribe to each
# other. B's identities are emptied, as the reseed step's truncate leaves them,
# and copied again from A by owner_copy(), the function the reseed step runs
# with --copy-as owner, as B's own superuser.
#
# Exit 0 when:
#   1  inside the marker (goat_reseed_copy names the subscription and the
#      session's user, application_name is <subscription>_copy, the
#      subscription's origin is set up), B holds exactly A's platform admins
#      and B's guard logged none of them;
#   2  the same copy without the marker row is stripped: B holds no platform
#      admin and the guard logged one row per grant (the test can see a strip);
#   3  run again inside the marker, B holds A's admins again (a run again
#      after a stripped or partial copy repairs it);
#   4  a copy that fails part-way (a table that does not exist at A) keeps
#      nothing: B holds what it held before;
#   5  after the subscription is enabled again, a grant A makes reaches B
#      through Spock as before;
#   6  spock-drift-watch's copy count (SYNC_PENDING_SQL, read from the
#      script) counts a table an enabled subscription has not finished
#      copying, and not one it has, nor one of a disabled subscription;
#   7  spock-reseed.py writers refuses (exit 1, GB-348) while that table's
#      copy is unfinished, and passes (exit 0) once it is.
# 1 otherwise.
#
#   IMAGE   postgres-spock image (required)
#   DOCKER  docker or podman (default docker)
#   KEEP=1  leave the containers up
set -euo pipefail
cd "$(dirname "$0")"
IMAGE="${IMAGE:?set IMAGE to a postgres-spock image}"
DOCKER="${DOCKER:-docker}"
HELPER="$(cd ../../../../scripts && pwd)/spock-reseed.py"
GUARD="$(cd ../../hub-authority && pwd)/kratos.sql"
PFX="ocopy-$$"
NET="$PFX-net"
PW="test-only-$$"
ok=1

cleanup() { [[ "${KEEP:-}" == 1 ]] && return; "$DOCKER" rm -f "$PFX-a" "$PFX-b" >/dev/null 2>&1 || true; "$DOCKER" network rm "$NET" >/dev/null 2>&1 || true; }
trap cleanup EXIT
q() { "$DOCKER" exec -i "$PFX-$1" psql -X -U postgres -d "$2" -v ON_ERROR_STOP=1 -tAq -c "$3"; }
pass() { echo "PASS  $1"; }
fail() { echo "FAIL  $1"; ok=0; }
admins() { q "$1" kratos "SELECT coalesce(string_agg(id::text, ',' ORDER BY id), '') FROM identities
                         WHERE coalesce(metadata_public -> 'groups', '[]') ? 'PLATFORM-ADMIN';"; }
refused() { q b kratos "SELECT count(*) FROM goat_ceiling_refused;"; }
wait_for() { local n=$1; shift; for _ in $(seq 1 "$n"); do "$@" >/dev/null 2>&1 && return 0; sleep 1; done; return 1; }
psql_of() { echo "$DOCKER exec -i $PFX-$1 psql -U postgres"; }
copy() { # copy <marker 1|0> <table...>: owner_copy as the reseed step runs it
  python3 - "$HELPER" "$(psql_of b)" "$(psql_of a)" "$@" <<'PY'
import importlib.util, sys
helper, node_cmd, site_cmd, marker, *tables = sys.argv[1:]
spec = importlib.util.spec_from_file_location("reseed", helper)
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
node, site = m.Side("node", node_cmd), m.Side("site", site_cmd)
m.owner_copy(node, site, "kratos", "sub_a_to_b", tables, marker == "1")
PY
}
empty_b() { # as the reseed step leaves it: subscription off, table emptied unreplicated
  q b kratos "SELECT spock.sub_disable('sub_a_to_b', immediate := true);" >/dev/null
  q b kratos "BEGIN; SELECT spock.repair_mode(true); TRUNCATE identities; COMMIT;" >/dev/null
}

"$DOCKER" network create "$NET" >/dev/null
for s in a b; do
  "$DOCKER" run -d --name "$PFX-$s" --network "$NET" -e POSTGRES_PASSWORD="$PW" "$IMAGE" \
    postgres -c config_file=/etc/postgresql/postgresql.conf -c cluster_name="site_$s" >/dev/null
done
# The image's first start runs a temporary server for its init and then
# restarts: ready means the init has logged that it is complete, then three
# answers in a row, a second apart.
init_done() { "$DOCKER" logs "$PFX-$1" 2>&1 | grep -q "PostgreSQL init process complete; ready for start up"; }
steady() { init_done "$1" || return 1; for _ in 1 2 3; do q "$1" postgres "SELECT 1;" >/dev/null 2>&1 || return 1; sleep 1; done; }
for s in a b; do wait_for 240 steady "$s" || { echo "FAIL: $s never started"; exit 1; }; done
for s in a b; do
  q "$s" postgres "CREATE ROLE replicator WITH SUPERUSER REPLICATION LOGIN PASSWORD '$PW';"
  "$DOCKER" exec --user root "$PFX-$s" bash -c "echo 'host all replicator 0.0.0.0/0 scram-sha-256' >> /etc/postgresql/pg_hba.conf"
  q "$s" postgres "SELECT pg_reload_conf();" >/dev/null
  [[ "$(q "$s" postgres "SELECT 1 FROM pg_database WHERE datname = 'kratos';")" == 1 ]] || q "$s" postgres "CREATE DATABASE kratos;"
  q "$s" kratos "CREATE EXTENSION IF NOT EXISTS spock;"
  q "$s" kratos "CREATE TABLE IF NOT EXISTS identities (id uuid PRIMARY KEY DEFAULT gen_random_uuid(), metadata_public jsonb);"
  "$DOCKER" exec -i "$PFX-$s" psql -U postgres -d kratos -v ON_ERROR_STOP=1 -q -c "SET client_min_messages = warning;" -f - < "$GUARD"
  q "$s" kratos "DELETE FROM goat_hub_site; INSERT INTO goat_hub_site (name) VALUES ('site_a');"
  q "$s" kratos "SELECT spock.node_create('site_$s', 'host=$PFX-$s dbname=kratos user=replicator password=$PW');" >/dev/null
  q "$s" kratos "SELECT spock.repset_add_table('default', 'identities');" >/dev/null
done
for pair in "a b" "b a"; do
  read -r prov sub <<<"$pair"
  q "$sub" kratos "SELECT spock.sub_create(subscription_name := 'sub_${prov}_to_${sub}',
      provider_dsn := 'host=$PFX-$prov dbname=kratos user=replicator password=$PW',
      replication_sets := ARRAY['default'], synchronize_data := false, forward_origins := ARRAY[]::text[]);" >/dev/null
done
replicating() { [[ "$(q "$1" kratos "SELECT count(*) FROM spock.sub_show_status() WHERE status = 'replicating';")" == 1 ]]; }
if ! { wait_for 90 replicating a && wait_for 90 replicating b; }; then echo "FAIL: subscriptions never replicated"; exit 1; fi

admin='{"groups":["PLATFORM-ADMIN","OPS"]}'; plain='{"groups":["OPS"]}'
q a kratos "INSERT INTO identities (metadata_public) SELECT '$admin' FROM generate_series(1, 3);
            INSERT INTO identities (metadata_public) SELECT '$plain' FROM generate_series(1, 4);"
seeded() { [[ "$(q b kratos "SELECT count(*) FROM identities;")" == 7 ]]; }
wait_for 60 seeded || { echo "FAIL: B never took A's rows"; exit 1; }
HUB_ADMINS="$(admins a)"

# 1 inside the marker
empty_b; r0=$(refused)
if copy 1 public.identities; then
  if [[ "$(admins b)" == "$HUB_ADMINS" && "$(refused)" == "$r0" ]]; then pass "1 copy inside the marker keeps the hub's 3 platform admins; the guard logged none"
  else fail "1 admins at B '$(admins b)' vs hub '$HUB_ADMINS'; refused $r0 -> $(refused)"; fi
else fail "1 the copy failed"; fi

# 2 without the marker row: the guard strips and logs (the test can see a strip)
q b kratos "DELETE FROM goat_reseed_copy;" >/dev/null
empty_b; r0=$(refused)
copy 0 public.identities || true
if [[ -z "$(admins b)" && $(( $(refused) - r0 )) -eq 3 ]]; then pass "2 the same copy without the marker row: 3 grants stripped and logged"
else fail "2 admins at B '$(admins b)'; refused $r0 -> $(refused)"; fi

# 3 run again inside the marker repairs it
if copy 1 public.identities && [[ "$(admins b)" == "$HUB_ADMINS" ]]; then pass "3 run again inside the marker: B holds the hub's admins again"
else fail "3 admins at B '$(admins b)'"; fi

# 4 a copy that fails part-way keeps nothing
before="$(q b kratos "SELECT count(*) || ':' || md5(string_agg(id::text || metadata_public::text, ',' ORDER BY id)) FROM identities;")"
if copy 1 public.identities public.no_such_table 2>/dev/null; then fail "4 a copy with a missing table succeeded"
else
  after="$(q b kratos "SELECT count(*) || ':' || md5(string_agg(id::text || metadata_public::text, ',' ORDER BY id)) FROM identities;")"
  if [[ "$before" == "$after" ]]; then pass "4 a copy that fails part-way rolls back: B unchanged"; else fail "4 B changed: $before -> $after"; fi
fi

# 5 the subscription carries the hub's grants again once enabled
q b kratos "DELETE FROM goat_reseed_copy;" >/dev/null
q b kratos "SELECT spock.sub_enable('sub_a_to_b', immediate := true);" >/dev/null
q a kratos "INSERT INTO identities (metadata_public) VALUES ('$admin');"
synced() { [[ "$(admins b)" == "$(admins a)" ]]; }
if wait_for 60 synced; then pass "5 after enable, a new hub grant reaches B through Spock"; else fail "5 B never took the new grant"; fi

# 6 drift-watch's count of unfinished copies, the query as the script holds it
DW="$(cd ../../../../ansible/roles/spock-drift-watch/files && pwd)/spock-drift-watch.sh"
PENDING_SQL="$(sed -n '/^SYNC_PENDING_SQL="/,/;"$/p' "$DW" | sed '1s/^SYNC_PENDING_SQL="//; $s/"$//')"
subid="$(q b kratos "SELECT sub_id FROM spock.subscription WHERE sub_name = 'sub_a_to_b';")"
q b kratos "DELETE FROM spock.local_sync_status WHERE sync_subid = $subid AND sync_relname = 'identities';
            INSERT INTO spock.local_sync_status (sync_kind, sync_subid, sync_nspname, sync_relname, sync_status, sync_statuslsn)
            VALUES ('d', $subid, 'public', 'identities', 'i', '0/0');" >/dev/null
n_stuck="$(q b kratos "$PENDING_SQL")"
q b kratos "SELECT spock.sub_disable('sub_a_to_b', immediate := true);" >/dev/null
n_off="$(q b kratos "$PENDING_SQL")"
q b kratos "SELECT spock.sub_enable('sub_a_to_b', immediate := true);" >/dev/null
set +e; python3 "$HELPER" writers --node-psql "$(psql_of b)" > /tmp/ocw-$$.txt 2>&1; w_stuck=$?; set -e
q b kratos "UPDATE spock.local_sync_status SET sync_status = 'r' WHERE sync_subid = $subid AND sync_relname = 'identities';" >/dev/null
n_done="$(q b kratos "$PENDING_SQL")"
set +e; python3 "$HELPER" writers --node-psql "$(psql_of b)" >/dev/null 2>&1; w_done=$?; set -e
if [[ "$w_stuck" == 1 && "$w_done" == 0 ]] && grep -q "GB-348: tables still being copied: kratos public.identities" /tmp/ocw-$$.txt; then
  pass "7 writers refuses while a copy is unfinished (GB-348) and passes once it is"
else fail "7 writers exit stuck=$w_stuck done=$w_done: $(cat /tmp/ocw-$$.txt)"; fi
rm -f /tmp/ocw-$$.txt
if [[ "$n_stuck" == 1 && "$n_off" == 0 && "$n_done" == 0 ]]; then pass "6 drift-watch counts an unfinished copy (1), not a disabled subscription's (0) nor a finished one (0)"
else fail "6 counts stuck=$n_stuck disabled=$n_off done=$n_done"; fi

if (( ok )); then echo "owner-copy: all passed"; else echo "owner-copy: FAILED"; exit 1; fi
