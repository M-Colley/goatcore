#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
#
# drive.sh — run the admin-stores migration (ADR 1296) on one site, phase by
# phase, with the backups, detection gates and rollbacks the ADR's Recovery
# section binds. merge.sh does the copy; this script decides whether a phase may
# start, records what it did, and says how to undo it.
#
#   drive.sh preflight   [--drill-record FILE] | --drill --goatnet NAME  [--offhost DEST]   (default record: the overlay's ops/drills/admin-stores-merge/record.json; --drill only on its drill_goatnet; --offhost: this host reaches DEST over SSH)
#   drive.sh backup      --stanza NAME --offhost DEST
#   drive.sh merge       [store ...]           (default: all three)
#   drive.sh rollback-merge STORE [--discard-writes]  (refused after drop-old; dumps the schema off-host first)
#   drive.sh drop-old    --point-of-no-return  (needs fresh backups and the drill record)
#   drive.sh restore-dump STORE                (after drop-old: rebuild the old database from its off-host dump)
#   drive.sh status
#
# Every phase writes one line to the run journal ($STATE_DIR/journal.tsv):
# UTC time, phase, result, detail. A drill measures recovery time from it.
#
# Gates (any one stops the run, prints why and the rollback command, exits 5):
#   - a replicated database on the site whose Spock subscriptions are not all
#     'replicating', or whose table sync is not all 'r' (ready)
#   - free replication slots on the site below the number of other sites (the
#     condition join-node phase 0 reports as GB-504)
#   - merge.sh exits non-zero (its own row and md5 comparison included)
#   - no backup recorded by `backup` in this run's state, or older than
#     MAX_BACKUP_AGE_HOURS, before merge or drop-old
#   - no drill record, or one without measured recovery time and rows lost,
#     unless this run is the drill (--drill); this holds for drop-old too
#   - preflight --offhost HOST:DIR: this host cannot reach HOST over SSH
#     non-interactively, DIR there is not a writable directory, or HOST has no
#     sha256sum (backup copies and checks each dump there)
#
# Settings (environment): DOCKER (docker), PG_CONTAINER (postgres-a),
# STATE_DIR (/var/lib/goat-admin-stores-merge), TARGET (goat_admin),
# PEERS (number of other sites in the goatnet; read from Spock when unset),
# MAX_BACKUP_AGE_HOURS (6), OFFHOST_COPY (scp -q), OFFHOST_HASH
# ("ssh HOST sha256sum" form, see offhost_hash below), OFFHOST_REACH (receives
# host and directory; the default asks the host over ssh, see offhost_reach).
set -uo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
DOCKER="${DOCKER:-docker}"; PG="${PG_CONTAINER:-postgres-a}"; export DOCKER PG_CONTAINER="$PG"
STATE_DIR="${STATE_DIR:-/var/lib/goat-admin-stores-merge}"
TARGET="${TARGET:-goat_admin}"
MAX_BACKUP_AGE_HOURS="${MAX_BACKUP_AGE_HOURS:-6}"
OFFHOST_COPY="${OFFHOST_COPY:-scp -q}"
STORES_ALL=(portal_registry id_console_onboard id_console_orgs)
OPTS="-c search_path=pg_catalog,pg_temp -c restrict_nonsystem_relation_kind=view,foreign-table -c standard_conforming_strings=on -c role=none"
JOURNAL="$STATE_DIR/journal.tsv"

q() { "$DOCKER" exec -e PGOPTIONS='-c search_path=pg_catalog,pg_temp -c restrict_nonsystem_relation_kind=view,foreign-table -c standard_conforming_strings=on -c role=none' "$PG" psql -X -q -U postgres -d "$1" -v ON_ERROR_STOP=1 -tA -c "$2"; }
now() { date -u +%Y-%m-%dT%H:%M:%SZ; }
note() { mkdir -p "$STATE_DIR" && printf '%s\t%s\t%s\t%s\n' "$(now)" "$1" "$2" "$3" >> "$JOURNAL"; }
say() { echo "drive: $*"; }
state_get() { [[ -f "$STATE_DIR/$1" ]] && cat "$STATE_DIR/$1"; }
state_put() { mkdir -p "$STATE_DIR" && printf '%s\n' "$2" > "$STATE_DIR/$1"; }

# stop <phase> <why> <rollback command>: the gate failed; nothing further runs.
stop() {
  note "$1" stopped "$2"
  say "STOPPED at $1: $2"
  say "rollback: $3"
  say "decision: the goatnet's platform admin on duty, then the operator (ADR 1296, Recovery)."
  exit 5
}

is_store() { local s; for s in "${STORES_ALL[@]}"; do [[ "$1" == "$s" ]] && return 0; done; return 1; }

# --- gates --------------------------------------------------------------------

gate_spock() { # gate_spock <phase> <rollback>
  local dbs db bad
  dbs=$(q postgres "SELECT datname FROM pg_database WHERE NOT datistemplate AND datallowconn ORDER BY 1") \
    || stop "$1" "cannot reach postgres in $PG" "$2"
  for db in $dbs; do
    [[ "$(q "$db" "SELECT count(*) FROM pg_extension WHERE extname = 'spock'")" == 1 ]] || continue
    # A database with the extension but no local Spock node does not replicate.
    [[ "$(q "$db" "SELECT count(*) FROM spock.local_node")" -ge 1 ]] || continue
    bad=$(q "$db" "SELECT string_agg(subscription_name || '=' || status, ', ') FROM spock.sub_show_status() WHERE status <> 'replicating'") \
      || stop "$1" "cannot read Spock subscriptions in $db" "$2"
    [[ -z "$bad" ]] || stop "$1" "Spock subscriptions in $db not replicating: $bad" "$2"
    # sync_status is type "char": text || "char" has no single operator, so it is cast to text.
    bad=$(q "$db" "SELECT string_agg(coalesce(sync_nspname || '.' || sync_relname, '(subscription)') || '=' || sync_status::text, ', ') FROM spock.local_sync_status WHERE sync_status <> 'r'") \
      || stop "$1" "cannot read Spock table sync in $db" "$2"
    [[ -z "$bad" ]] || stop "$1" "Spock table sync in $db not ready: $bad" "$2"
  done
}

gate_capacity() { # gate_capacity <phase> <rollback>: GB-504's condition
  local max used peers
  max=$(q postgres "SELECT setting::int FROM pg_settings WHERE name = 'max_replication_slots'") || stop "$1" "cannot read max_replication_slots" "$2"
  used=$(q postgres "SELECT count(*) FROM pg_replication_slots") || stop "$1" "cannot read pg_replication_slots" "$2"
  # Other sites: Spock's node list in a replicated database, less this one.
  if [[ -z "${PEERS:-}" ]]; then
    peers=0
    if [[ "$(q netbird "SELECT count(*) FROM pg_extension WHERE extname = 'spock'" 2>/dev/null)" == 1 ]]; then
      peers=$(q netbird "SELECT greatest(count(*) - 1, 0) FROM spock.node") || stop "$1" "cannot read Spock's node list" "$2"
    fi
  else peers=$PEERS; fi
  (( max - used >= peers )) \
    || stop "$1" "GB-504: $((max - used)) free replication slots, $peers other sites need one each once $TARGET replicates" "$2"
}

gate_backup() { # gate_backup <phase> <rollback>
  local at label age
  label=$(state_get backup.label); at=$(state_get backup.epoch)
  [[ -n "$label" && -n "$at" ]] || stop "$1" "no backup recorded for this run (run: drive.sh backup)" "$2"
  age=$(( ($(date -u +%s) - at) / 3600 ))
  (( age < MAX_BACKUP_AGE_HOURS )) || stop "$1" "the recorded backup $label is ${age}h old (limit ${MAX_BACKUP_AGE_HOURS}h); take a fresh one" "$2"
  [[ -s "$STATE_DIR/dumps.tsv" ]] || stop "$1" "no off-host dump recorded for this run" "$2"
  local s
  for s in "${STORES_ALL[@]}"; do
    [[ "$(q postgres "SELECT count(*) FROM pg_database WHERE datname = '$s'")" == 1 ]] || continue
    grep -q "^$s	" "$STATE_DIR/dumps.tsv" || stop "$1" "no verified off-host dump of $s in this run" "$2"
  done
}

gate_drill() { # gate_drill <phase> <rollback>
  local rec; rec=$(state_get drill.mode)
  [[ "$rec" == drill ]] && return 0
  [[ "$rec" == record ]] || stop "$1" "preflight has not run for this state directory" "$2"
}

# --- phases -------------------------------------------------------------------

# The drill record the deployment overlay keeps (an assembled tree copies the
# overlay's ops/ over this tree, so it sits at this path on a site).
DEFAULT_DRILL_RECORD="$HERE/../../drills/admin-stores-merge/record.json"

phase_preflight() {
  local rec="${DRILL_RECORD:-$DEFAULT_DRILL_RECORD}" drill=0 goatnet="" dg dest=""
  while (( $# )); do case "$1" in
    --drill-record) rec="$2"; shift 2 ;; --drill) drill=1; shift ;; --goatnet) goatnet="$2"; shift 2 ;;
    --offhost) dest="$2"; shift 2 ;;
    *) say "unknown argument $1"; exit 2 ;; esac; done
  [[ -z "$dest" || ( "${dest%%:*}" != "" && "${dest#*:}" != "" && "$dest" == *:* ) ]] \
    || { say "--offhost needs HOST:DIR"; exit 2; }
  if (( drill )); then
    # Only the goatnet the drill record names as the drill's may run as the drill.
    dg=$( [[ -f "$rec" ]] && python3 -I -c 'import json,sys; print(json.load(open(sys.argv[1])).get("drill_goatnet") or "")' "$rec" 2>/dev/null)
    [[ -n "$dg" && "$goatnet" == "$dg" ]] \
      || stop preflight "--drill runs only on the drill goatnet ('${dg:-none named in $rec}'); this run says '${goatnet:-nothing}' (--goatnet)" "none needed: nothing has changed"
    state_put drill.mode drill; note preflight drill "this run is the drill; its journal is the measurement"
  else
    [[ -n "$rec" && -f "$rec" ]] || stop preflight "no drill record at $rec (or --drill-record FILE); the drill on a development goatnet comes first" "none needed: nothing has changed"
    python3 -I - "$rec" <<'PY' || stop preflight "the drill record $rec is incomplete" "none needed: nothing has changed"
import json, sys
r = json.load(open(sys.argv[1]))
need = {"goatnet": str, "date": str, "recovery_time_seconds": (int, float), "rows_lost": int, "verdict": str}
bad = [k for k, t in need.items() if not isinstance(r.get(k), t)]
if bad or r.get("verdict") != "pass" or r["recovery_time_seconds"] <= 0:
    print("drill record: missing or invalid " + ", ".join(bad or ["verdict pass / recovery_time_seconds > 0"]), file=sys.stderr)
    sys.exit(1)
PY
    state_put drill.mode record; state_put drill.record "$rec"
    note preflight ok "drill record $rec"
  fi
  # The second host, before anything moves: backup copies each dump there and
  # reads its hash back over SSH, as this user, with no prompt.
  if [[ -n "$dest" ]]; then
    offhost_reach "${dest%%:*}" "${dest#*:}" \
      || stop preflight "this host cannot reach its second host ${dest%%:*} over SSH without a prompt, or ${dest#*:} there is not a writable directory, or that host has no sha256sum; backup copies each dump there before any merge" "none needed: nothing has changed"
    note preflight ok "second host $dest reachable"; say "second host $dest reachable over SSH"
  fi
  gate_spock preflight "none needed: nothing has changed"
  gate_capacity preflight "none needed: nothing has changed"
  note preflight ok "gates passed"; say "preflight passed"
}

phase_backup() {
  local stanza="" dest="" s label dump sum rsum host path
  while (( $# )); do case "$1" in
    --stanza) stanza="$2"; shift 2 ;; --offhost) dest="$2"; shift 2 ;;
    *) say "unknown argument $1"; exit 2 ;; esac; done
  [[ -n "$stanza" && "$dest" == *:* ]] || { say "backup needs --stanza NAME and --offhost HOST:DIR"; exit 2; }
  gate_drill backup "none needed: nothing has changed"
  # 1. A full pgBackRest backup, its label recorded.
  "$DOCKER" exec "$PG" pgbackrest --stanza="$stanza" --type=full backup >/dev/null \
    || stop backup "pgBackRest full backup failed" "none needed: nothing has changed"
  label=$("$DOCKER" exec "$PG" pgbackrest --stanza="$stanza" --output=json info \
          | python3 -I -c 'import json,sys; b=json.load(sys.stdin)[0]["backup"]; print(b[-1]["label"] if b else "")') \
    || stop backup "cannot read the backup label" "none needed: nothing has changed"
  [[ -n "$label" ]] || stop backup "pgBackRest reports no backup" "none needed: nothing has changed"
  # The epoch is written last, after every dump is verified: a backup that stops
  # partway leaves no epoch, and the gate refuses it.
  rm -f "$STATE_DIR/backup.epoch"
  state_put backup.label "$label"; state_put backup.stanza "$stanza"; state_put backup.offhost "$dest"
  note backup pgbackrest "$label"
  # 2. A custom-format dump of each source database, copied off the host and verified there.
  host="${dest%%:*}"; path="${dest#*:}"
  : > "$STATE_DIR/dumps.tsv"
  for s in "${STORES_ALL[@]}"; do
    [[ "$(q postgres "SELECT count(*) FROM pg_database WHERE datname = '$s'")" == 1 ]] || continue
    dump="$STATE_DIR/$s-$(date -u +%Y%m%dT%H%M%SZ).dump"
    "$DOCKER" exec -e PGOPTIONS="$OPTS" "$PG" pg_dump -U postgres -d "$s" -Fc > "$dump" \
      || stop backup "dump of $s failed" "none needed: nothing has changed"
    "$DOCKER" exec -i "$PG" pg_restore --list < "$dump" >/dev/null \
      || stop backup "the dump of $s does not read back" "none needed: nothing has changed"
    sum=$(sha256sum "$dump" | cut -d' ' -f1)
    $OFFHOST_COPY "$dump" "$dest/" || stop backup "copy of the $s dump to $dest failed" "none needed: nothing has changed"
    rsum=$(offhost_hash "$host" "$path/$(basename "$dump")") \
      || stop backup "cannot read the $s dump back on $host" "none needed: nothing has changed"
    [[ "$rsum" == "$sum" ]] || stop backup "the $s dump on $host differs from the one taken" "none needed: nothing has changed"
    printf '%s\t%s\t%s\t%s\n' "$s" "$dump" "$dest/$(basename "$dump")" "$sum" >> "$STATE_DIR/dumps.tsv"
    note backup dump "$s $sum on $dest"
  done
  state_put backup.epoch "$(date -u +%s)"
  say "backup recorded: pgBackRest $label; dumps on $dest"
}

# offhost_put <file>: copy to the recorded second host and check its sha256 there.
offhost_put() {
  local f=$1 dest host path sum rsum
  dest=$(state_get backup.offhost); [[ -n "$dest" ]] || return 1
  host="${dest%%:*}"; path="${dest#*:}"
  sum=$(sha256sum "$f" | cut -d' ' -f1)
  $OFFHOST_COPY "$f" "$dest/" || return 1
  rsum=$(offhost_hash "$host" "$path/$(basename "$f")") || return 1
  [[ "$rsum" == "$sum" ]]
}

# The hash of a file on the off-host copy. OFFHOST_HASH overrides the command
# (it receives host and path); the default asks the host over ssh.
offhost_hash() {
  if [[ -n "${OFFHOST_HASH:-}" ]]; then $OFFHOST_HASH "$1" "$2"
  else ssh -o BatchMode=yes "$1" sha256sum "$2" | cut -d' ' -f1; fi
}

# offhost_reach <host> <dir>: the host answers over SSH without a prompt, <dir>
# is a writable directory there, and sha256sum runs there. OFFHOST_REACH
# overrides the command (it receives host and directory).
offhost_reach() {
  if [[ -n "${OFFHOST_REACH:-}" ]]; then $OFFHOST_REACH "$1" "$2"
  else
    local d; d=$(printf '%q' "$2")
    ssh -o BatchMode=yes -o ConnectTimeout=15 "$1" "test -d $d && test -w $d && command -v sha256sum >/dev/null" </dev/null
  fi
}

phase_merge() {
  local stores=("$@") s rc
  (( ${#stores[@]} )) || stores=("${STORES_ALL[@]}")
  for s in "${stores[@]}"; do is_store "$s" || { say "unknown store $s"; exit 2; }; done
  gate_drill merge "none needed: nothing has changed"
  gate_backup merge "none needed: nothing has changed"
  gate_spock merge "none needed: nothing has changed"
  for s in "${stores[@]}"; do
    "$HERE/merge.sh" "$s" "$s" --target "$TARGET" --fingerprint-out "$STATE_DIR/fp.$s"; rc=$?
    case $rc in
      0) note merge ok "$s" ;;
      *) stop merge "merge.sh $s exited $rc" "$0 rollback-merge $s (drops $TARGET.$s; the source database was not modified)" ;;
    esac
  done
  gate_spock merge "$0 rollback-merge <store> for each store merged in this run"
  say "merged: ${stores[*]}. Next: switch each service's connection string (admin_stores_shared_database: true), then check its health."
}

phase_rollback_merge() {
  local s="" discard=0 live rc dump
  while (( $# )); do case "$1" in --discard-writes) discard=1; shift ;; *) s="$1"; shift ;; esac; done
  is_store "$s" || { say "rollback-merge needs a store name"; exit 2; }
  # A merge killed mid-run leaves the old database held at connection limit 0;
  # give it back its recorded limit first, so the services can use it again.
  if [[ -f "$STATE_DIR/hold.$s" ]]; then
    local lim; lim=$(cat "$STATE_DIR/hold.$s")
    [[ "$lim" =~ ^-?[0-9]+$ ]] || stop rollback-merge "$STATE_DIR/hold.$s does not hold a connection limit" "restore it by hand: ALTER DATABASE $s CONNECTION LIMIT -1"
    q postgres "ALTER DATABASE $s CONNECTION LIMIT $lim" >/dev/null \
      || stop rollback-merge "cannot restore $s's connection limit to $lim" "retry when postgres answers"
    rm -f "$STATE_DIR/hold.$s"; note rollback-merge ok "$s: connection limit $lim restored after an interrupted merge"
  fi
  # After drop-old the new schema is the only current copy.
  [[ "$(q postgres "SELECT count(*) FROM pg_database WHERE datname = '$s'")" == 1 ]] \
    || stop rollback-merge "the old database $s is gone (drop-old has run): $TARGET.$s is the only current copy" \
            "none: keep $TARGET.$s; to go back to an old database use $0 restore-dump $s"
  live=$(q postgres "SELECT count(*) FROM pg_stat_activity WHERE datname = '$TARGET' AND backend_type = 'client backend' AND pid <> pg_backend_pid()") \
    || stop rollback-merge "cannot reach postgres in $PG" "retry when postgres answers"
  [[ "$live" == 0 ]] || stop rollback-merge "$live client session(s) in $TARGET: the services were switched" \
    "point the connection strings back first (admin_stores_shared_database: false, run the store roles), then $0 rollback-merge $s"
  "$HERE/merge.sh" "$s" "$s" --target "$TARGET" --verify-only; rc=$?
  case $rc in
    6) note rollback-merge ok "$s: no schema to drop"; say "nothing to roll back: no $TARGET.$s"; return 0 ;;
    0) ;;
    3) (( discard )) || stop rollback-merge "$TARGET.$s holds writes its old database does not (difference above)" \
         "$0 rollback-merge $s --discard-writes drops them after an off-host dump of the schema; or keep the switch" ;;
    *) stop rollback-merge "cannot compare $TARGET.$s with $s (merge.sh exited $rc)" "retry when postgres answers" ;;
  esac
  # The schema goes off the host before it is dropped.
  dump="$STATE_DIR/$TARGET-$s-$(date -u +%Y%m%dT%H%M%SZ).dump"
  "$DOCKER" exec -e PGOPTIONS="$OPTS" "$PG" pg_dump -U postgres -d "$TARGET" --schema="$s" -Fc > "$dump" \
    || stop rollback-merge "dump of $TARGET.$s failed; nothing dropped" "retry"
  offhost_put "$dump" || stop rollback-merge "the dump of $TARGET.$s did not reach the second host intact; nothing dropped" "retry after $0 backup"
  note rollback-merge dump "$TARGET.$s $(sha256sum "$dump" | cut -d' ' -f1)"
  q "$TARGET" "DROP SCHEMA $s CASCADE" >/dev/null || stop rollback-merge "drop of $TARGET.$s failed" "retry"
  note rollback-merge ok "$s$( (( discard )) && echo ' (writes discarded; schema dumped off-host)')"
  say "rolled back: $TARGET.$s dumped off-host and dropped; $s is untouched"
}

phase_drop_old() {
  local confirmed=0 s live
  [[ "${1:-}" == --point-of-no-return ]] && confirmed=1
  (( confirmed )) || { say "drop-old removes the old databases; after it, recovery is a restore. Re-run with --point-of-no-return."; exit 2; }
  gate_drill drop-old "none needed: nothing has changed"
  gate_backup drop-old "none needed: nothing has changed"
  for s in "${STORES_ALL[@]}"; do
    [[ "$(q postgres "SELECT count(*) FROM pg_database WHERE datname = '$s'")" == 1 ]] || continue
    grep -q "^$s	" "$STATE_DIR/dumps.tsv" || stop drop-old "no verified off-host dump of $s in this run" "none needed: nothing has changed"
    live=$(q postgres "SELECT count(*) FROM pg_stat_activity WHERE datname = '$s' AND backend_type = 'client backend'")
    [[ "$live" == 0 ]] || stop drop-old "$live client session(s) still use $s" "none needed: nothing has changed"
    [[ "$(q "$TARGET" "SELECT count(*) FROM pg_namespace WHERE nspname = '$s'")" == 1 ]] \
      || stop drop-old "no $TARGET.$s: $s was never merged" "none needed: nothing has changed"
    [[ -s "$STATE_DIR/fp.$s" ]] || stop drop-old "no fingerprint of $s saved at merge time" "none needed: nothing has changed"
    [[ "$("$HERE/merge.sh" "$s" "$s" --print-fingerprint 2>/dev/null)" == "$(cat "$STATE_DIR/fp.$s")" ]] \
      || stop drop-old "$s changed after it was merged; dropping it would lose those writes" "none needed: nothing has changed"
  done
  for s in "${STORES_ALL[@]}"; do
    [[ "$(q postgres "SELECT count(*) FROM pg_database WHERE datname = '$s'")" == 1 ]] || continue
    q postgres "DROP DATABASE $s" >/dev/null || stop drop-old "drop of $s failed" "$0 restore-dump $s"
    note drop-old ok "$s"
  done
  say "old databases dropped. From here recovery is $0 restore-dump <store> or a point-in-time restore (ADR 1296, Recovery)."
}

phase_restore_dump() {
  local s="${1:-}" local_dump
  is_store "$s" || { say "restore-dump needs a store name"; exit 2; }
  local_dump=$(awk -F'\t' -v s="$s" '$1 == s {print $2}' "$STATE_DIR/dumps.tsv" 2>/dev/null | tail -1)
  [[ -n "$local_dump" && -f "$local_dump" ]] || { say "no local copy of the $s dump in $STATE_DIR; fetch it from the off-host copy listed in dumps.tsv"; exit 2; }
  [[ "$(sha256sum "$local_dump" | cut -d' ' -f1)" == "$(awk -F'\t' -v s="$s" '$1 == s {print $4}' "$STATE_DIR/dumps.tsv" | tail -1)" ]] \
    || { say "the local $s dump does not match its recorded hash"; exit 4; }
  q postgres "CREATE DATABASE $s" >/dev/null || { say "cannot create $s (does it exist?)"; exit 4; }
  "$DOCKER" exec -i "$PG" pg_restore -U postgres -d "$s" --exit-on-error < "$local_dump" \
    || { say "restore of $s failed"; exit 4; }
  note restore-dump ok "$s"; say "restored $s from $local_dump"
}

phase_status() { if [[ -f "$JOURNAL" ]]; then column -t -s $'\t' "$JOURNAL"; else say "no journal in $STATE_DIR"; fi; }

cmd="${1:-}"; shift 2>/dev/null || true
case "$cmd" in
  preflight) phase_preflight "$@" ;;
  backup) phase_backup "$@" ;;
  merge) phase_merge "$@" ;;
  rollback-merge) phase_rollback_merge "$@" ;;
  drop-old) phase_drop_old "$@" ;;
  restore-dump) phase_restore_dump "$@" ;;
  status) phase_status ;;
  *) sed -n '3,39p' "$0"; exit 2 ;;
esac
