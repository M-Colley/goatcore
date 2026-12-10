#!/usr/bin/env bash
# wal-retention-governor: choose archive_timeout from how far the Spock
# subscribers have fallen behind. Installed by the pgbackrest role as
# /usr/local/sbin/wal-retention-governor, run by wal-retention-governor.timer.
#
# Why. archive_timeout closes a part-filled 16 MB WAL segment so pgBackRest can
# archive it. Each early close moves the WAL position to the next segment
# boundary, and max_slot_wal_keep_size counts WAL position, so while a
# subscriber is away every early close spends a whole segment of the cap that
# keeps its slot alive. Replication to connected peers streams per commit and
# does not depend on archive_timeout.
#
#   connected  every logical slot within RECOVER_SEGMENTS: archive_timeout = CONNECTED
#              (fresh backups; padding costs nothing because no slot is holding WAL)
#   degraded   any logical slot more than DEGRADE_SEGMENTS behind: archive_timeout = DEGRADED
#              (the cap lasts longer for the absent peer)
#   between    keep the current value (no flapping)
#
# Behaviour under bad conditions:
#   - Postgres down, docker hung, any query error: change nothing, log, exit 2.
#   - Standby (pg_is_in_recovery): change nothing, exit 0. ALTER SYSTEM is
#     refused there and a standby holds no logical slots of its own.
#   - Invalidated slots (wal_status = lost, restart_lsn NULL) hold no WAL and are
#     not counted.
#   - Physical slots (a streaming standby) are not counted.
#   - A role run that writes CONNECTED back while a peer is away is corrected on
#     the next run (at most one interval).
# Its only write is ALTER SYSTEM SET archive_timeout plus pg_reload_conf().
#
# Settings come from the environment (EnvironmentFile in the systemd unit);
# every one has a default so the script runs bare in tests.
set -uo pipefail

CONTAINER="${WRG_CONTAINER:-postgres-a}"
CONNECTED="${WRG_CONNECTED:-1min}"
DEGRADED="${WRG_DEGRADED:-15min}"
DEGRADE_SEGMENTS="${WRG_DEGRADE_SEGMENTS:-15}"
RECOVER_SEGMENTS="${WRG_RECOVER_SEGMENTS:-2}"
QUERY_TIMEOUT="${WRG_QUERY_TIMEOUT:-20}"
DOCKER="${WRG_DOCKER:-docker}"
TAG=wal-retention-governor

log() { logger -t "$TAG" -- "$*" 2>/dev/null || true; echo "$TAG: $*"; }
fail() { log "no change: $*"; exit 2; }

[[ "$DEGRADE_SEGMENTS" =~ ^[0-9]+$ && "$RECOVER_SEGMENTS" =~ ^[0-9]+$ ]] \
  || fail "segment thresholds must be whole numbers (degrade=$DEGRADE_SEGMENTS recover=$RECOVER_SEGMENTS)"
(( RECOVER_SEGMENTS < DEGRADE_SEGMENTS )) \
  || fail "recover threshold ($RECOVER_SEGMENTS) must be below degrade threshold ($DEGRADE_SEGMENTS)"
for v in "$CONNECTED" "$DEGRADED"; do
  [[ "$v" =~ ^[0-9]+(s|min|h)$ ]] || fail "archive_timeout values must look like 60s, 1min or 1h (got '$v')"
done

# One query, one value. -q drops command tags. Every session carries the same
# options, even for catalog-only reads: one form everywhere.
q() {
  timeout "$QUERY_TIMEOUT" "$DOCKER" exec -u postgres \
    -e PGOPTIONS='-c search_path=pg_catalog,pg_temp -c restrict_nonsystem_relation_kind=view,foreign-table -c standard_conforming_strings=on -c role=none' \
    "$CONTAINER" psql -X -q -U postgres -At -v ON_ERROR_STOP=1 -c "$1"
}

recovery=$(q "SELECT pg_is_in_recovery()") || fail "cannot reach postgres in $CONTAINER"
if [[ "$recovery" == "t" ]]; then
  exit 0
fi

seconds() { q "SELECT extract(epoch FROM interval '$1')::int"; }
connected_s=$(seconds "$CONNECTED") || fail "CONNECTED '$CONNECTED' is not an interval"
degraded_s=$(seconds "$DEGRADED") || fail "DEGRADED '$DEGRADED' is not an interval"

behind=$(q "SELECT coalesce(max(ceil(pg_wal_lsn_diff(pg_current_wal_lsn(), restart_lsn)
              / pg_size_bytes(current_setting('wal_segment_size'))::numeric)), 0)::int
            FROM pg_replication_slots
            WHERE slot_type = 'logical' AND restart_lsn IS NOT NULL") \
  || fail "cannot read pg_replication_slots"
current_s=$(q "SELECT extract(epoch FROM current_setting('archive_timeout')::interval)::int") \
  || fail "cannot read archive_timeout"
[[ "$behind" =~ ^[0-9]+$ && "$current_s" =~ ^[0-9]+$ ]] \
  || fail "unexpected reading (behind='$behind' archive_timeout='$current_s')"

want=""
if (( behind > DEGRADE_SEGMENTS )); then
  (( current_s != degraded_s )) && want="$DEGRADED"
elif (( behind <= RECOVER_SEGMENTS )); then
  (( current_s != connected_s )) && want="$CONNECTED"
fi

[[ -z "$want" ]] && exit 0

q "ALTER SYSTEM SET archive_timeout = '$want'" >/dev/null || fail "ALTER SYSTEM refused"
q "SELECT pg_reload_conf()" >/dev/null || fail "reload refused after ALTER SYSTEM (takes effect at next reload)"
log "archive_timeout ${current_s}s -> $want (furthest logical slot $behind segment(s) behind)"
