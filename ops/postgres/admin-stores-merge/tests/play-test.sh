#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# shellcheck disable=SC2015  # ok and bad always return 0, so "A && ok || bad" is a true if-then-else
#
# Test for ops/ansible/admin-stores-migrate.yml, the play goatbuilder
# migrate admin-stores runs for each step of each site: the play installs
# drive.sh and the drill record, runs drive.sh's phases against a real
# PostgreSQL 16 with pgBackRest, prints drive.sh's lines, and fails the step
# when drive.sh stops, with the rollback line in its output where the verb
# reads it. The host is this machine (connection local, no become); the
# portal and the console are not run here, so the stop step has nothing to stop.
#   IMAGE=<postgres-spock image> ops/postgres/admin-stores-merge/tests/play-test.sh   (DOCKER=podman for Podman)
#
# Cases:
#   P0  preflight with a second host this host cannot reach: the step fails before anything moves, drive.sh says why
#   P1  preflight --drill: the tool and the drill record installed, drive.sh's preflight passes, the second host checked
#   P2  merge before any backup: the step fails, and drive.sh's STOPPED and rollback lines are in the output
#   P3  backup: drive.sh's backup passes through the play (stanza and off-host from the play's vars)
#   P4  stop with no services: passes, stops nothing
#   P5  merge: the three stores are in goat_admin, rows equal
#   P6  preflight with no drill record in the tree and no --drill: the step fails, the stale record removed
#   P7  an unknown step is refused before anything runs
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
PLAYDIR="$HERE/../../../ansible"
DOCKER="${DOCKER:-docker}"
if [[ -z "${IMAGE:-}" ]]; then
  IMAGE="$(sed -n '/^  postgres-spock:/,/^  [a-z]/s/^ *fleet: //p' "$HERE/../../../pins/fleet-pins.yaml" | head -1 | tr -d '"' \
    | sed "s/{{ *ghcr_org *}}/${GHCR_ORG:-usareur-af}/")"
fi
[[ -n "$IMAGE" ]] || { echo "set IMAGE to the postgres-spock image"; exit 2; }
command -v ansible-playbook >/dev/null || { echo "ansible-playbook is not on PATH"; exit 2; }
PG=play-test-$$
WORK=$(mktemp -d); OFF="$WORK/offhost"; mkdir -p "$OFF"
# shellcheck disable=SC2016  # $1 and $2 belong to the generated script
printf '#!/usr/bin/env bash\ncp "$1" "${2#local:}"\n' > "$WORK/offhost-copy"; chmod +x "$WORK/offhost-copy"
# shellcheck disable=SC2016  # $2 belongs to the generated script
printf '#!/usr/bin/env bash\nsha256sum "$2" | cut -d" " -f1\n' > "$WORK/offhost-hash"; chmod +x "$WORK/offhost-hash"
# shellcheck disable=SC2016  # $2 belongs to the generated script
printf '#!/usr/bin/env bash\n[[ -d "$2" && -w "$2" ]]\n' > "$WORK/offhost-reach"; chmod +x "$WORK/offhost-reach"
printf '{"drill_goatnet":"dev","verdict":"not-run"}\n' > "$WORK/record.json"
pass=0; failn=0
ok()  { echo "PASS  $1"; pass=$((pass+1)); }
bad() { echo "FAIL  $1"; failn=$((failn+1)); }
q() { "$DOCKER" exec "$PG" psql -X -q -U postgres -d "$1" -v ON_ERROR_STOP=1 -tA -c "$2"; }
trap '"$DOCKER" rm -f "$PG" >/dev/null 2>&1; rm -rf "$WORK"' EXIT

# play <step> [extra -e ...]: the step on this machine; its exit code; output in $WORK/out.
play() {
  local step=$1; shift
  (cd "$PLAYDIR" && ANSIBLE_STDOUT_CALLBACK=default ansible-playbook -i localhost, -c local admin-stores-migrate.yml \
    -e target=localhost -e ansible_become=false -e admin_stores_migrate_step="$step" \
    -e admin_stores_migrate_root="$WORK/root" -e admin_stores_migrate_state_dir="$WORK/state" \
    -e admin_stores_migrate_docker="$DOCKER" -e postgres_container_name="$PG" \
    -e admin_stores_migrate_record="$WORK/record.json" -e pgbackrest_stanza=t \
    -e admin_stores_merge_offhost="local:$OFF" \
    -e "{\"admin_stores_migrate_env\": {\"OFFHOST_COPY\": \"$WORK/offhost-copy\", \"OFFHOST_HASH\": \"$WORK/offhost-hash\", \"OFFHOST_REACH\": \"$WORK/offhost-reach\"}}" \
    "$@") > "$WORK/out" 2>&1
  echo $?
}
expect() { local label=$1 want=$2 rc; shift 2; rc=$(play "$@")
  if [[ "$want" == fail && "$rc" != 0 ]] || [[ "$rc" == "$want" ]]; then ok "$label"; else bad "$label (rc=$rc, want $want)"; sed 's/^/      /' "$WORK/out" | tail -25; fi; }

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

# P0
expect "P0 preflight with an unreachable second host -> the step fails" fail preflight -e admin_stores_migrate_drill_goatnet=dev \
  -e admin_stores_merge_offhost="local:$WORK/nowhere"
grep -q '"drive: STOPPED at preflight: this host cannot reach its second host local over SSH' "$WORK/out" \
  && ok "P0b drive.sh's STOPPED line names the second host" || bad "P0b"

# P1
expect "P1 preflight --drill through the play" 0 preflight -e admin_stores_migrate_drill_goatnet=dev
[[ -x "$WORK/root/ops/postgres/admin-stores-merge/drive.sh" && -x "$WORK/root/ops/postgres/admin-stores-merge/merge.sh" \
   && -f "$WORK/root/ops/drills/admin-stores-merge/record.json" ]] && ok "P1b drive.sh, merge.sh and the drill record installed" || bad "P1b"
grep -q "drive: preflight passed" "$WORK/out" && grep -q "drive: second host local:$OFF reachable over SSH" "$WORK/out" \
  && ok "P1c drive.sh's lines are printed, the second host checked" || bad "P1c"

# P2
expect "P2 merge before any backup -> the step fails" fail merge
grep -q '"drive: STOPPED at merge: no backup recorded' "$WORK/out" && grep -q '"drive: rollback: none needed: nothing has changed' "$WORK/out" \
  && ok "P2b drive.sh's STOPPED and rollback lines are in the output, quoted, as the verb reads them" || bad "P2b"

# P3
expect "P3 backup through the play" 0 backup
[[ "$(find "$OFF" -type f | wc -l)" -eq 3 ]] && ok "P3b three dumps on the off-host copy" || bad "P3b"

# P4
expect "P4 stop with no services" 0 stop -e admin_stores_migrate_services=

# P5
expect "P5 merge through the play" 0 merge
[[ "$(q goat_admin "SELECT count(*) FROM portal_registry.r") $(q goat_admin "SELECT count(*) FROM id_console_onboard.r") $(q goat_admin "SELECT count(*) FROM id_console_orgs.r")" == "200 200 200" ]] \
  && ok "P5b the three stores are in goat_admin, rows equal" || bad "P5b"

# P6
rm -f "$WORK/record.json"
expect "P6 preflight with no drill record -> the step fails" fail preflight
[[ ! -e "$WORK/root/ops/drills/admin-stores-merge/record.json" ]] && grep -q "no drill record" "$WORK/out" \
  && ok "P6b the host's stale record is removed and drive.sh says why" || bad "P6b"

# P7
expect "P7 an unknown step is refused" fail drop-old
grep -q "admin_stores_migrate_step must be one of" "$WORK/out" && ok "P7b says which steps exist" || bad "P7b"

echo "admin-stores-migrate play: $pass passed, $failn failed"
(( failn == 0 ))
