#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# shellcheck disable=SC2015  # ok and bad always return 0, so "A && ok || bad" is a true if-then-else
#
# Test for drive.sh: the backups, gates and rollbacks ADR 1296's Recovery
# section binds, against a real PostgreSQL 16 with pgBackRest.
#   IMAGE=<postgres-spock image> ops/postgres/admin-stores-merge/drive-test.sh   (DOCKER=podman for Podman)
#
# The off-host copy is a local directory here (OFFHOST_COPY=cp, OFFHOST_HASH
# reads it); on a site it is another host over scp and ssh.
#
# Cases:
#   D1  preflight with no drill record                 -> stopped, exit 5, nothing changed
#   D2  preflight with an incomplete drill record      -> stopped, exit 5
#   D3  merge before any backup                        -> stopped, exit 5, rollback printed
#   D3c preflight with a Spock node in a database: the table-sync gate reads sync_status, type "char" -> passes
#   D4  drill preflight, then backup: pgBackRest label and three verified off-host dumps recorded
#   D5  an off-host dump that differs from the one taken -> stopped, exit 5
#   D6  a backup older than the limit                  -> merge stopped, exit 5
#   D7  merge of all three stores                      -> exit 0, journal records each
#   D8  rollback-merge while a client uses the new database -> stopped, the switch-back printed
#   D9  rollback-merge with no client                  -> schema dropped, source untouched
#   D10 drop-old without --point-of-no-return          -> exit 2, nothing dropped
#   D11 drop-old in the drill                          -> old databases dropped
#   D12 restore-dump after drop-old                    -> old database back, rows equal
#   D13 production preflight with a complete drill record -> passes
#   D3a --drill on a goatnet the record does not name -> stopped
#   R1  preflight --offhost a second host this host cannot reach (or no such directory) -> stopped, exit 5, nothing recorded
#   R2  preflight --offhost with the default ssh check, to a host that does not resolve -> stopped, exit 5
#   R3  preflight --offhost a reachable writable directory -> passes, says so
#   R4  preflight --offhost without HOST:DIR -> exit 2
#   S3  a store without a verified dump -> merge stopped
#   B1  rollback-merge: writes in the new schema refused unless --discard-writes, which dumps it off-host first;
#       after drop-old, refused (the only current copy)
#   S1  drop-old: an old database written after the merge, or a store never merged -> stopped
#   K   rollback-merge restores the connection limit a killed merge left at 0
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
DRIVE="$HERE/../drive.sh"
DOCKER="${DOCKER:-docker}"; export DOCKER
# The postgres-spock image a goatnet deploys (ops/pins/fleet-pins.yaml), unless IMAGE is set.
if [[ -z "${IMAGE:-}" ]]; then
  IMAGE="$(sed -n '/^  postgres-spock:/,/^  [a-z]/s/^ *fleet: //p' "$HERE/../../../pins/fleet-pins.yaml" | head -1 | tr -d '"' \
    | sed "s/{{ *ghcr_org *}}/${GHCR_ORG:-usareur-af}/")"
fi
[[ -n "$IMAGE" ]] || { echo "set IMAGE to the postgres-spock image"; exit 2; }
PG=drive-test-$$; export PG_CONTAINER=$PG
WORK=$(mktemp -d); export STATE_DIR="$WORK/state"; OFF="$WORK/offhost"; mkdir -p "$OFF"
# The test's second host is a directory: "local:DIR" stands for HOST:DIR.
export OFFHOST_COPY="$WORK/offhost-copy" OFFHOST_HASH="$WORK/offhost-hash" OFFHOST_REACH="$WORK/offhost-reach"
# shellcheck disable=SC2016  # $1 and $2 belong to the generated script
printf '#!/usr/bin/env bash\ncp "$1" "${2#local:}"\n' > "$OFFHOST_COPY"; chmod +x "$OFFHOST_COPY"
# shellcheck disable=SC2016  # $2 belongs to the generated script
printf '#!/usr/bin/env bash\nsha256sum "$2" | cut -d" " -f1\n' > "$OFFHOST_HASH"; chmod +x "$OFFHOST_HASH"
# shellcheck disable=SC2016  # $2 belongs to the generated script
printf '#!/usr/bin/env bash\n[[ -d "$2" && -w "$2" ]]\n' > "$OFFHOST_REACH"; chmod +x "$OFFHOST_REACH"
pass=0; failn=0
ok()  { echo "PASS  $1"; pass=$((pass+1)); }
bad() { echo "FAIL  $1"; failn=$((failn+1)); }
run() { "$DRIVE" "$@" > "$WORK/out" 2>&1; echo $?; }
expect() { local label=$1 want=$2 rc; shift 2; rc=$(run "$@")
  if [[ "$rc" == "$want" ]]; then ok "$label"; else bad "$label (rc=$rc, want $want)"; sed 's/^/      /' "$WORK/out" | head -10; fi; }
q() { "$DOCKER" exec "$PG" psql -X -q -U postgres -d "$1" -v ON_ERROR_STOP=1 -tA -c "$2"; }
trap '"$DOCKER" rm -f "$PG" >/dev/null 2>&1; rm -rf "$WORK"' EXIT

"$DOCKER" run -d --name "$PG" -e POSTGRES_HOST_AUTH_METHOD=trust "$IMAGE" postgres \
  -c config_file=/etc/postgresql/postgresql.conf -c archive_mode=on \
  -c "archive_command=pgbackrest --stanza=t archive-push %p" >/dev/null
for _ in $(seq 1 90); do "$DOCKER" exec "$PG" pg_isready -q -h 127.0.0.1 -U postgres && break; sleep 2; done
# shellcheck disable=SC2016  # $PGDATA expands inside the container
"$DOCKER" exec --user root "$PG" bash -c 'mkdir -p /etc/pgbackrest /var/lib/pgbackrest /var/log/pgbackrest /var/spool/pgbackrest \
  && printf "[global]\nrepo1-path=/var/lib/pgbackrest\nlog-level-console=warn\n[t]\npg1-path=%s\n" "$PGDATA" > /etc/pgbackrest/pgbackrest.conf \
  && chown -R postgres /etc/pgbackrest /var/lib/pgbackrest /var/log/pgbackrest /var/spool/pgbackrest'
"$DOCKER" exec --user postgres "$PG" pgbackrest --stanza=t stanza-create >/dev/null 2>&1 || bad "setup: stanza-create"

for s in portal_registry id_console_onboard id_console_orgs; do
  q postgres "CREATE DATABASE $s" >/dev/null
  q "$s" "CREATE TABLE r (id bigserial PRIMARY KEY, v text); INSERT INTO r (v) SELECT 'v' || g FROM generate_series(1, 200) g;" >/dev/null
done

# D1, D2
expect "D1 preflight with no drill record -> stopped" 5 preflight
printf '{"goatnet":"dev","date":"2026-12-04","verdict":"pass"}' > "$WORK/half.json"
expect "D2 incomplete drill record -> stopped" 5 preflight --drill-record "$WORK/half.json"
rm -rf "$STATE_DIR"

# D3
printf '{"drill_goatnet":"dev","verdict":"not-run"}' > "$WORK/drill.json"
expect "D3a --drill on a goatnet the record does not name -> stopped" 5 preflight --drill --goatnet prod --drill-record "$WORK/drill.json"
# R1-R4  the second host is checked before anything moves
expect "R1 preflight --offhost an unreachable second host -> stopped" 5 preflight --drill --goatnet dev --drill-record "$WORK/drill.json" --offhost "local:$WORK/nowhere"
grep -q "STOPPED at preflight: this host cannot reach its second host local over SSH" "$WORK/out" && grep -q "rollback: none needed" "$WORK/out" \
  && ! grep -q "preflight.ok.second host" "$STATE_DIR/journal.tsv" && ok "R1b says why and records no pass" || bad "R1b"
OFFHOST_REACH="" expect "R2 the default ssh check, a host that does not resolve -> stopped" 5 preflight --drill --goatnet dev --drill-record "$WORK/drill.json" --offhost "nohost.invalid:/srv/dumps"
expect "R3 preflight --offhost a reachable directory" 0 preflight --drill --goatnet dev --drill-record "$WORK/drill.json" --offhost "local:$OFF"
grep -q "second host local:$OFF reachable over SSH" "$WORK/out" && ok "R3b says the second host is reachable" || bad "R3b"
expect "R4 --offhost without HOST:DIR -> exit 2" 2 preflight --drill --goatnet dev --drill-record "$WORK/drill.json" --offhost "nodir"
expect "D3 preflight --drill on the drill goatnet" 0 preflight --drill --goatnet dev --drill-record "$WORK/drill.json"
expect "D3 merge before any backup -> stopped" 5 merge
grep -q "rollback: none needed" "$WORK/out" && ok "D3b the stop prints the rollback" || bad "D3b no rollback printed"

# D3c  a database with Spock and a local node: gate_spock reads spock.local_sync_status, whose sync_status is "char"
q postgres "CREATE DATABASE spock_gate" >/dev/null
q spock_gate "CREATE EXTENSION spock" >/dev/null
q spock_gate "SELECT spock.node_create(node_name := 'gate', dsn := 'dbname=spock_gate')" >/dev/null
expect "D3c preflight with a Spock node: the table-sync gate reads sync_status (\"char\")" 0 preflight --drill --goatnet dev --drill-record "$WORK/drill.json"
q postgres "DROP DATABASE spock_gate WITH (FORCE)" >/dev/null

# D4
expect "D4 backup" 0 backup --stanza t --offhost "local:$OFF"
[[ -n "$(cat "$STATE_DIR/backup.label" 2>/dev/null)" && "$(wc -l < "$STATE_DIR/dumps.tsv")" -eq 3 && "$(find "$OFF" -type f | wc -l)" -eq 3 ]] \
  && ok "D4b pgBackRest label and three off-host dumps recorded" || bad "D4b label or dumps missing"

# D5
saved="$OFFHOST_HASH"; export OFFHOST_HASH="$WORK/bad-hash"
printf '#!/usr/bin/env bash\necho 0000\n' > "$OFFHOST_HASH"; chmod +x "$OFFHOST_HASH"
expect "D5 an off-host copy that differs -> stopped" 5 backup --stanza t --offhost "local:$OFF"
export OFFHOST_HASH="$saved"
expect "D5b backup again" 0 backup --stanza t --offhost "local:$OFF"

# S3  the backup gate needs one verified dump per existing store
cp "$STATE_DIR/dumps.tsv" "$WORK/dumps.keep"; grep -v '^id_console_orgs	' "$WORK/dumps.keep" > "$STATE_DIR/dumps.tsv"
expect "S3 a missing dump of one store -> merge stopped" 5 merge
grep -q "no verified off-host dump of id_console_orgs" "$WORK/out" && ok "S3b names the store" || bad "S3b"
cp "$WORK/dumps.keep" "$STATE_DIR/dumps.tsv"

# D6
MAX_BACKUP_AGE_HOURS=0 expect "D6 a backup older than the limit -> merge stopped" 5 merge

# D7
expect "D7 merge of all three stores" 0 merge
[[ "$(grep -c $'\tmerge\tok\t' "$STATE_DIR/journal.tsv")" -eq 3 ]] && ok "D7b the journal records each store" || bad "D7b journal"

# D8, D9
"$DOCKER" exec -d "$PG" psql -U postgres -d goat_admin -c "SELECT pg_sleep(20)" >/dev/null; sleep 2
expect "D8 rollback-merge while a client uses goat_admin -> stopped" 5 rollback-merge portal_registry
grep -q "point the connection strings back first" "$WORK/out" && ok "D8b the switch-back is printed" || bad "D8b no switch-back printed"
q postgres "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname='goat_admin' AND pid<>pg_backend_pid()" >/dev/null
expect "D9 rollback-merge" 0 rollback-merge portal_registry
[[ "$(q goat_admin "SELECT count(*) FROM pg_namespace WHERE nspname='portal_registry'")" == 0 && "$(q portal_registry "SELECT count(*) FROM r")" == 200 ]] \
  && ok "D9b schema dropped, source untouched" || bad "D9b"
expect "D9c merge again after the rollback" 0 merge portal_registry

# B1  rollback-merge refuses to discard writes made in the new schema
q goat_admin "INSERT INTO id_console_onboard.r (v) VALUES ('written after the switch')" >/dev/null
expect "B1 rollback-merge with writes in the new schema -> stopped" 5 rollback-merge id_console_onboard
grep -q -- "--discard-writes" "$WORK/out" && ok "B1b the stop names --discard-writes" || bad "B1b"
n0=$(find "$OFF" -type f | wc -l)
expect "B1c rollback-merge --discard-writes" 0 rollback-merge id_console_onboard --discard-writes
[[ "$(find "$OFF" -type f | wc -l)" -eq $((n0 + 1)) && "$(q goat_admin "SELECT count(*) FROM pg_namespace WHERE nspname='id_console_onboard'")" == 0 ]] \
  && ok "B1d the schema was dumped off-host, then dropped" || bad "B1d"
expect "B1e merge again" 0 merge id_console_onboard

# S1  drop-old refuses a store whose old database changed after the merge, or that was never merged
q id_console_onboard "INSERT INTO r (v) VALUES ('late write to the old database')" >/dev/null
expect "S1 drop-old after a write to an old database -> stopped" 5 drop-old --point-of-no-return
grep -q "changed after it was merged" "$WORK/out" && ok "S1b says why" || bad "S1b"
q id_console_onboard "DELETE FROM r WHERE v = 'late write to the old database'" >/dev/null
q goat_admin "DROP SCHEMA portal_registry CASCADE" >/dev/null
expect "S1c drop-old with a store not merged -> stopped" 5 drop-old --point-of-no-return
grep -q "was never merged" "$WORK/out" && ok "S1d says why" || bad "S1d"
[[ "$(q postgres "SELECT count(*) FROM pg_database WHERE datname IN ('portal_registry','id_console_onboard','id_console_orgs')")" == 3 ]] \
  && ok "S1e nothing dropped" || bad "S1e"
expect "S1f merge portal_registry again" 0 merge portal_registry

# K   rollback-merge gives an old database left at limit 0 by a killed merge its recorded limit
q postgres "ALTER DATABASE id_console_orgs CONNECTION LIMIT 5" >/dev/null
printf '5\n' > "$STATE_DIR/hold.id_console_orgs"; q postgres "ALTER DATABASE id_console_orgs CONNECTION LIMIT 0" >/dev/null
expect "K rollback-merge after an interrupted merge" 0 rollback-merge id_console_orgs
[[ "$(q postgres "SELECT datconnlimit FROM pg_database WHERE datname='id_console_orgs'")" == 5 && ! -f "$STATE_DIR/hold.id_console_orgs" ]] \
  && ok "Kb the recorded limit (5) is back and the record is gone" || bad "Kb"
q postgres "ALTER DATABASE id_console_orgs CONNECTION LIMIT -1" >/dev/null
expect "Kc merge again" 0 merge id_console_orgs

# D10, D11, D12
expect "D10 drop-old without --point-of-no-return" 2 drop-old
[[ "$(q postgres "SELECT count(*) FROM pg_database WHERE datname IN ('portal_registry','id_console_onboard','id_console_orgs')")" == 3 ]] \
  && ok "D10b nothing dropped" || bad "D10b"
expect "D11 drop-old in the drill" 0 drop-old --point-of-no-return
[[ "$(q postgres "SELECT count(*) FROM pg_database WHERE datname IN ('portal_registry','id_console_onboard','id_console_orgs')")" == 0 ]] \
  && ok "D11b old databases dropped" || bad "D11b"
expect "B1f rollback-merge after drop-old -> stopped" 5 rollback-merge portal_registry
grep -q "only current copy" "$WORK/out" && [[ "$(q goat_admin "SELECT count(*) FROM portal_registry.r")" == 200 ]] \
  && ok "B1g the only current copy is kept" || bad "B1g"
expect "D12 restore-dump" 0 restore-dump id_console_orgs
[[ "$(q id_console_orgs "SELECT count(*) FROM r")" == 200 ]] && ok "D12b rows equal after restore" || bad "D12b"

# D13
printf '{"goatnet":"dev","date":"2026-12-04","recovery_time_seconds":312,"rows_lost":0,"verdict":"pass"}' > "$WORK/full.json"
rm -rf "$STATE_DIR"
expect "D13 production preflight with a complete drill record" 0 preflight --drill-record "$WORK/full.json"

echo "admin-stores-merge drive: $pass passed, $failn failed"
(( failn == 0 ))
