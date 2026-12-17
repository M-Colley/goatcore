#!/usr/bin/env bash
# Integration test for files/wal-retention-governor.sh against a real
# PostgreSQL 16 with a real logical replication slot. Needs only docker.
#
#   ops/ansible/roles/pgbackrest/tests/wal-retention-governor/run.sh
#
# Cases:
#   1  no logical slot                      -> archive_timeout set to CONNECTED
#   2  slot more than DEGRADE segments back -> DEGRADED
#   3  slot between the two thresholds      -> value kept (no flapping)
#   4  slot caught up (advanced)            -> CONNECTED
#   5  invalidated slot does not count      -> stays CONNECTED
#   6  postgres unreachable                 -> exit 2, nothing changed
#   7  bad thresholds                       -> exit 2 before touching postgres
#   7b/c malformed archive_timeout values   -> exit 2 before touching postgres
#   8  standby                              -> exit 0, nothing changed
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
GOV="$HERE/../../files/wal-retention-governor.sh"
IMAGE="${WRG_TEST_IMAGE:-docker.io/library/postgres:16}"
DOCKER="${DOCKER:-docker}"   # podman works too: DOCKER=podman
export WRG_DOCKER="$DOCKER"
P=wrg-test-primary-$$
S=wrg-test-standby-$$
NET=wrg-test-net-$$
pass=0; failn=0

cleanup() { "$DOCKER" rm -f "$P" "$S" >/dev/null 2>&1 || true; "$DOCKER" network rm "$NET" >/dev/null 2>&1 || true; }
trap cleanup EXIT

ok()  { echo "PASS  $1"; pass=$((pass+1)); }
bad() { echo "FAIL  $1"; failn=$((failn+1)); }
# check <label-pass> <label-fail> <test...>: run the test, record pass or fail.
check() { local good=$1 badmsg=$2; shift 2; if "$@"; then ok "$good"; else bad "$badmsg"; fi; }
is() { [[ "$1" == "$2" ]]; }
psqlp() { "$DOCKER" exec -u postgres "$P" psql -X -q -At -c "$1"; }
timeout_s() { psqlp "SELECT extract(epoch FROM current_setting('archive_timeout')::interval)::int"; }
gov() { WRG_CONTAINER="${1:-$P}" WRG_CONNECTED=1min WRG_DEGRADED=15min WRG_DEGRADE_SEGMENTS=4 WRG_RECOVER_SEGMENTS=1 "$GOV" >/dev/null 2>&1; }
# wait_ready <container>: wait until postgres accepts TCP connections. The
# image's entrypoint runs a temporary server during init that listens on the
# Unix socket only and then stops, so a socket check can pass before the real
# server is up; TCP answers only on the real server.
wait_ready() {
  for _ in $(seq 1 90); do
    "$DOCKER" exec "$1" pg_isready -q -h 127.0.0.1 -p 5432 -U postgres 2>/dev/null && return 0
    sleep 1
  done
  echo "FAIL  $1 did not accept TCP connections within 90s"; "$DOCKER" logs --tail 30 "$1" 2>&1; exit 1
}
# Push the WAL position forward N segments; a slot that does not consume falls N behind.
switch_wal() { for _ in $(seq 1 "$1"); do psqlp "SELECT pg_logical_emit_message(false,'wrg','x'); SELECT pg_switch_wal();" >/dev/null; done; }

"$DOCKER" network create "$NET" >/dev/null
"$DOCKER" run -d --name "$P" --network "$NET" -e POSTGRES_PASSWORD=t -e POSTGRES_HOST_AUTH_METHOD=trust "$IMAGE" \
  -c wal_level=logical -c max_replication_slots=8 -c max_wal_senders=8 -c archive_mode=on -c archive_command=/bin/true \
  -c max_slot_wal_keep_size=64MB >/dev/null
wait_ready "$P"
# shellcheck disable=SC2016  # $PGDATA expands inside the container
"$DOCKER" exec -u postgres "$P" bash -c 'echo "host replication all all trust" >> "$PGDATA/pg_hba.conf"'
psqlp "ALTER SYSTEM SET archive_timeout = '7min'" >/dev/null; psqlp "SELECT pg_reload_conf()" >/dev/null

# 1
gov; check "1 no logical slot -> connected (1min)" "1 got $(timeout_s)s" is "$(timeout_s)" 60

# 2  (thresholds in this test: degrade > 4 segments, recover <= 1)
psqlp "SELECT pg_create_logical_replication_slot('wrg_peer','test_decoding')" >/dev/null
switch_wal 6
gov; check "2 slot 6 segments behind -> degraded (15min)" "2 got $(timeout_s)s" is "$(timeout_s)" 900

# 3  advance to 3 segments behind: between thresholds, keep 15min
lsn_back3=$(psqlp "SELECT pg_current_wal_lsn() - 3*pg_size_bytes(current_setting('wal_segment_size'))")
psqlp "SELECT pg_replication_slot_advance('wrg_peer', '$lsn_back3'::pg_lsn)" >/dev/null
gov; check "3 slot 3 segments behind -> kept degraded" "3 got $(timeout_s)s" is "$(timeout_s)" 900

# 4  caught up: a slot whose restart point is the current WAL position. A new
#    slot starts there, which is the caught-up state, without depending on when
#    a running-transactions record lets an advanced slot's restart_lsn move.
psqlp "SELECT pg_drop_replication_slot('wrg_peer')" >/dev/null
psqlp "SELECT pg_create_logical_replication_slot('wrg_peer','test_decoding')" >/dev/null
gov; check "4 slot caught up -> connected" "4 got $(timeout_s)s" is "$(timeout_s)" 60

# 5  invalidate the slot past max_slot_wal_keep_size (64MB = 4 segments); a lost slot holds no WAL
switch_wal 8; psqlp "CHECKPOINT" >/dev/null; switch_wal 2; psqlp "CHECKPOINT" >/dev/null
st=$(psqlp "SELECT wal_status FROM pg_replication_slots WHERE slot_name='wrg_peer'")
gov
if [[ "$st" == lost && "$(timeout_s)" == 60 ]]; then ok "5 invalidated slot not counted -> connected"
elif [[ "$st" != lost ]]; then bad "5 could not invalidate the slot (wal_status=$st)"
else bad "5 got $(timeout_s)s"; fi
psqlp "SELECT pg_drop_replication_slot('wrg_peer')" >/dev/null

# 6  unreachable postgres: exit 2, unchanged
before=$(timeout_s)
set +e; WRG_CONTAINER=wrg-no-such-container-$$ WRG_DEGRADE_SEGMENTS=4 WRG_RECOVER_SEGMENTS=1 "$GOV" >/dev/null 2>&1; rc=$?; set -e
if [[ $rc == 2 && "$(timeout_s)" == "$before" ]]; then ok "6 unreachable -> exit 2, unchanged"; else bad "6 rc=$rc"; fi

# 7  recover threshold not below degrade
set +e; WRG_CONTAINER="$P" WRG_DEGRADE_SEGMENTS=3 WRG_RECOVER_SEGMENTS=3 "$GOV" >/dev/null 2>&1; rc=$?; set -e
check "7 bad thresholds -> exit 2" "7 rc=$rc" is "$rc" 2

# 7b archive_timeout values are checked before they reach SQL
set +e; WRG_CONTAINER="$P" WRG_DEGRADE_SEGMENTS=4 WRG_RECOVER_SEGMENTS=1 WRG_DEGRADED="15min'; SELECT 1; --" "$GOV" >/dev/null 2>&1; rc=$?; set -e
check "7b malformed interval -> exit 2" "7b rc=$rc" is "$rc" 2
set +e; WRG_CONTAINER="$P" WRG_DEGRADE_SEGMENTS=4 WRG_RECOVER_SEGMENTS=1 WRG_CONNECTED="1 min" "$GOV" >/dev/null 2>&1; rc=$?; set -e
check "7c interval with a space -> exit 2" "7c rc=$rc" is "$rc" 2

# 8  standby: base backup of the primary, started in recovery
psqlp "ALTER SYSTEM SET archive_timeout = '9min'" >/dev/null; psqlp "SELECT pg_reload_conf()" >/dev/null
"$DOCKER" run -d --name "$S" --network "$NET" -e PGPASSWORD=t --entrypoint bash "$IMAGE" -c \
  "set -e; mkdir -p /tmp/s && chown postgres /tmp/s && chmod 700 /tmp/s; \
   gosu postgres pg_basebackup -h $P -U postgres -D /tmp/s -R -X stream && \
   exec gosu postgres postgres -D /tmp/s -c wal_level=logical" >/dev/null
wait_ready "$S"
sb() { "$DOCKER" exec -u postgres "$S" psql -X -q -At -c "$1"; }
before=$(sb "SELECT extract(epoch FROM current_setting('archive_timeout')::interval)::int")
set +e; gov "$S"; rc=$?; set -e
after=$(sb "SELECT extract(epoch FROM current_setting('archive_timeout')::interval)::int")
inrec=$(sb "SELECT pg_is_in_recovery()")
if [[ $rc == 0 && "$inrec" == t && "$before" == "$after" ]]; then ok "8 standby -> exit 0, unchanged"; else bad "8 rc=$rc recovery=$inrec ${before}s->${after}s"; fi

echo "wal-retention-governor: $pass passed, $failn failed"
(( failn == 0 ))
