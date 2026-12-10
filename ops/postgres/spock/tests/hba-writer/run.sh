#!/usr/bin/env bash
# ops/ansible/files/postgres-a-hba.py against a postgres-spock image, on the
# image's own postgresql.conf and pg_hba.conf as production runs them
# (ops/compose/mgmt-host/docker-compose.yml). Checks:
#   - the local block and the ident block are written, Postgres reloads, and
#     the script's own checks pass (no rule errors, the block above its
#     anchor);
#   - the block matches first: an OS user its map names logs in as the mapped
#     role over the socket, and an OS user the map does not name is refused;
#   - a rerun writes nothing and the file is unchanged;
#   - a second caller's block, written by its own run, stays through the first
#     caller's reruns, and the first caller's rerun changes nothing;
#   - a line the server rejects fails the run, both files go back as they
#     were, and postgres-a still starts after a restart;
#   - a line added after the writer is a loaded rule after its reload, and is
#     still in the file after the next writer run;
#   - with the block named with no lines it is gone and both OS users log in
#     as before; the second caller's block is still there.
#
#   IMAGE=ghcr.io/usareur-af/postgres-spock@sha256:<digest> ./run.sh

set -euo pipefail
cd "$(dirname "$0")"

IMAGE="${IMAGE:?set IMAGE to a postgres-spock image}"
NAME="hba-writer-$$"
SCRIPT="../../../../ansible/files/postgres-a-hba.py"
FAILS=0

cleanup() { docker rm -fv "$NAME" >/dev/null 2>&1 || true; }
trap cleanup EXIT

docker run -d --name "$NAME" -e POSTGRES_PASSWORD=unused "$IMAGE" \
  postgres -c config_file=/etc/postgresql/postgresql.conf >/dev/null
for _ in $(seq 1 90); do
  if docker exec "$NAME" psql -U postgres -tAXc 'SELECT 1' >/dev/null 2>&1; then break; fi
  sleep 1
done
sleep 2
for _ in $(seq 1 30); do
  if docker exec "$NAME" psql -U postgres -tAXc 'SELECT 1' >/dev/null 2>&1; then break; fi
  sleep 1
done

q() { docker exec -u postgres "$NAME" psql -U postgres -d postgres -tAXq -c "$1"; }
expect() { # expect <what> <got> <want>
  if [ "$2" = "$3" ]; then echo "PASS $1"; else echo "FAIL $1: got [$2], want [$3]"; FAILS=$((FAILS + 1)); fi
}
spec() { # spec <block name> <anchor> <type> <hba line or empty> <ident line or empty>
  python3 -c '
import base64, json, sys
name, anchor, kind, line, ident = sys.argv[1:6]
print(base64.b64encode(json.dumps({"blocks": [{
  "name": name, "anchor": anchor, "types": [kind],
  "lines": [line] if line else [], "ident_lines": [ident] if ident else []}]}).encode()).decode())' "$@"
}
# The role's anchor (tasks/postgres-a-hba.yml): the image's trust line, or the
# peer rule an image built from #3014 on carries in its place.
LOCAL_ANCHOR='^\s*local\s+all\s+all\s+(trust|peer\s+map=postgres-a-local)(\s|$)'
writer() { python3 "$SCRIPT" "$NAME" "$(spec local "$LOCAL_ANCHOR" local "$1" "$2")"; }
other() { python3 "$SCRIPT" "$NAME" "$(spec other '^\s*host\s+all\s+all\s' host "$1" "$2")"; }
as_os_user() { # as_os_user <uid> -> ok, or the first line of the refusal
  local out
  if out="$(docker exec -u "$1" "$NAME" psql -U probe_app -d probe_app -tAXc 'SELECT current_user' 2>&1)"; then
    echo "ok $out"
  else
    echo "$out" | grep -o 'Peer authentication failed for user "[^"]*"' | head -1
  fi
}

q "CREATE ROLE probe_app LOGIN" >/dev/null
q "CREATE DATABASE probe_app OWNER probe_app" >/dev/null
HBA="$(q 'SHOW hba_file')"
IDENT="$(q 'SHOW ident_file')"
expect "before the writer, root logs in as probe_app" "$(as_os_user 0)" "ok probe_app"

LOCAL="local probe_app probe_app peer map=probe"
MAP="probe postgres probe_app"
expect "first run changes both files" "$(writer "$LOCAL" "$MAP")" '{"hba_changed": true, "ident_changed": true}'
expect "the mapped OS user (postgres) logs in as probe_app" "$(as_os_user 26)" "ok probe_app"
expect "an OS user the map does not name (root) is refused by the block" "$(as_os_user 0)" \
  'Peer authentication failed for user "probe_app"'
BLOCK_LINE="$(q "SELECT line_number FROM pg_hba_file_rules WHERE 'probe_app' = ANY(user_name) AND type = 'local'")"
TRUST_LINE="$(q "SELECT min(line_number) FROM pg_hba_file_rules WHERE type = 'local' AND database = '{all}' AND user_name = '{all}'")"
expect "the block's rule is above the first local all/all rule" "$([ "$BLOCK_LINE" -lt "$TRUST_LINE" ] && echo yes)" "yes"

BEFORE="$(docker exec "$NAME" cat "$HBA")"
expect "a rerun changes nothing" "$(writer "$LOCAL" "$MAP")" '{"hba_changed": false, "ident_changed": false}'
expect "a rerun leaves the file as it was" "$(docker exec "$NAME" cat "$HBA")" "$BEFORE"
expect "one local block" "$(docker exec "$NAME" grep -c 'BEGIN goat local' "$HBA")" "1"

OTHER="host probe_app probe_app 198.51.100.7/32 scram-sha-256"
OTHER_MAP="other root probe_app"
expect "a second caller writes its own block" "$(other "$OTHER" "$OTHER_MAP")" '{"hba_changed": true, "ident_changed": true}'
BOTH_HBA="$(docker exec "$NAME" cat "$HBA")"
BOTH_IDENT="$(docker exec "$NAME" cat "$IDENT")"
expect "the first caller's rerun leaves it" "$(writer "$LOCAL" "$MAP")" '{"hba_changed": false, "ident_changed": false}'
expect "pg_hba.conf is as both callers left it" "$(docker exec "$NAME" cat "$HBA")" "$BOTH_HBA"
expect "pg_ident.conf is as both callers left it" "$(docker exec "$NAME" cat "$IDENT")" "$BOTH_IDENT"
expect "the second caller's rerun changes nothing" "$(other "$OTHER" "$OTHER_MAP")" '{"hba_changed": false, "ident_changed": false}'

REJECTED="local probe_app probe_app peeer"
writer "$REJECTED" "$MAP" >/dev/null 2>&1 && R=0 || R=$?
expect "a line the server rejects fails the run" "$R" "1"
expect "pg_hba.conf is back as it was" "$(docker exec "$NAME" cat "$HBA")" "$BOTH_HBA"
docker restart "$NAME" >/dev/null
for _ in $(seq 1 60); do
  if docker exec "$NAME" psql -U postgres -tAXc 'SELECT 1' >/dev/null 2>&1; then break; fi
  sleep 1
done
expect "postgres-a starts after a restart" "$(q 'SELECT 1')" "1"

APPENDED="host probe_app probe_app 192.0.2.0/24 scram-sha-256"
docker exec -u 0 "$NAME" sh -c "echo '$APPENDED' >> '$HBA'"
q 'SELECT pg_reload_conf()' >/dev/null
expect "a line appended after the writer is a loaded rule" \
  "$(q "SELECT count(*) FROM pg_hba_file_rules WHERE type = 'host' AND 'probe_app' = ANY(user_name) AND address = '192.0.2.0' AND error IS NULL")" "1"
expect "the next writer run keeps it" "$(writer "$LOCAL" "$MAP")" '{"hba_changed": false, "ident_changed": false}'
expect "it is still in the file" "$(docker exec "$NAME" grep -cxF "$APPENDED" "$HBA")" "1"

expect "the block named with no lines is taken out" "$(writer "" "")" '{"hba_changed": true, "ident_changed": true}'
expect "no local block left in pg_hba.conf" "$(docker exec "$NAME" grep -c 'goat local' "$HBA" || true)" "0"
expect "no local block left in pg_ident.conf" "$(docker exec "$NAME" grep -c 'goat local' "$IDENT" || true)" "0"
expect "the second caller's blocks are still there" \
  "$(docker exec "$NAME" grep -cxF "$OTHER" "$HBA"):$(docker exec "$NAME" grep -cxF "$OTHER_MAP" "$IDENT")" "1:1"
expect "root logs in as probe_app again" "$(as_os_user 0)" "ok probe_app"

if [ "$FAILS" -gt 0 ]; then echo "$FAILS failed"; exit 1; fi
echo "all passed"
