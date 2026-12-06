#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# change-journal-settle: run cj.settle() (or, with `prune`, cj.prune()) in each
# journaled database. Installed by the change-journal role as
# /usr/local/sbin/change-journal-settle, run by change-journal-settle.timer and
# change-journal-prune.timer.
#
#   change-journal-settle [settle|prune]
#
# settle gives committed journal entries their order, origin and commit time;
# a peer is served only settled entries. One run per database holds an
# advisory lock, so two runs never number entries at once.
#
# Under bad conditions: Postgres down or a query failing changes nothing in that
# database and the run exits 2 after trying the others; a standby (the journal
# reaches it by physical replication) and a database without the journal are
# skipped and logged.
set -uo pipefail

MODE="${1:-settle}"
CONTAINER="${CJ_CONTAINER:-postgres-a}"
DATABASES="${CJ_DATABASES:-netbird}"
PRUNE_AFTER="${CJ_PRUNE_AFTER:-30 days}"
QUERY_TIMEOUT="${CJ_QUERY_TIMEOUT:-60}"
DOCKER="${CJ_DOCKER:-docker}"
TAG=change-journal-settle

log() { logger -t "$TAG" -- "$*" 2>/dev/null || true; echo "$TAG: $*"; }

case "$MODE" in settle|prune) ;; *) log "usage: $0 [settle|prune]"; exit 1 ;; esac
[[ "$PRUNE_AFTER" =~ ^[0-9]+\ (days|hours)$ ]] || { log "CJ_PRUNE_AFTER must look like '30 days' (got '$PRUNE_AFTER')"; exit 1; }

q() {  # <database> <sql>
  timeout "$QUERY_TIMEOUT" "$DOCKER" exec -u postgres \
    -e PGOPTIONS='-c search_path=pg_catalog,pg_temp -c restrict_nonsystem_relation_kind=view,foreign-table -c standard_conforming_strings=on -c role=none' \
    "$CONTAINER" psql -X -q -At -v ON_ERROR_STOP=1 -d "$1" -c "$2"
}

failed=0
for db in $DATABASES; do
  [[ "$db" =~ ^[a-z_][a-z0-9_]*$ ]] || { log "$db: not a database name; skipped"; failed=1; continue; }
  state=$(q "$db" "SELECT CASE WHEN pg_is_in_recovery() THEN 'standby' WHEN to_regnamespace('cj') IS NULL THEN 'absent' ELSE 'ok' END") \
    || { log "$db: Postgres did not answer; nothing changed"; failed=1; continue; }
  case "$state" in
    standby) log "$db: standby; nothing to do"; continue ;;
    absent)  log "$db: no journal installed; skipped"; failed=1; continue ;;
  esac
  if [[ "$MODE" == settle ]]; then
    out=$(q "$db" "BEGIN; SELECT pg_advisory_xact_lock(hashtext('cj.settle')); SELECT cj.settle(); COMMIT;" | tail -n 1) \
      || { log "$db: cj.settle() failed; nothing changed"; failed=1; continue; }
    [[ "$out" == 0 ]] || log "$db: settled $out entries"
  else
    out=$(q "$db" "SELECT cj.prune('$PRUNE_AFTER'::interval)") \
      || { log "$db: cj.prune() failed; nothing changed"; failed=1; continue; }
    log "$db: pruned $out delete markers older than $PRUNE_AFTER"
  fi
done
[[ "$failed" == 0 ]] || exit 2
exit 0
