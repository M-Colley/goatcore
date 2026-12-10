#!/usr/bin/env bash
# The image's Unix socket signs in by peer through the postgres-a-local map,
# whose postgres and root lines the entrypoint keeps in $PGDATA/pg_ident.conf.
#   - a new data directory initialises: the init files run over the socket
#   - postgres and root sign in as any role; another named uid is refused
#   - a later start keeps the block once and every other line of the file, so a
#     line another writer adds to the map (spire-server -> spire) still works
#   - a missing block is written back at the next start
#   - a file with a BEGIN marker and no END marker stops the start (exit 65)
# Usage: run.sh <image>
set -euo pipefail
image="${1:?usage: run.sh <image>}"
name="local-ident-$$"
vol="local-ident-$$"
ident=/var/lib/pgsql/16/data/pg_ident.conf
trap 'docker rm -fv "$name" >/dev/null 2>&1 || true; docker volume rm "$vol" >/dev/null 2>&1 || true' EXIT

fails=0
check() { # check <description> <expected> <actual>
  if [ "$2" = "$3" ]; then echo "PASS: $1"; else echo "FAIL: $1: want '$2', got '$3'"; fails=$((fails + 1)); fi
}

start() {
  docker run -d --name "$name" -e POSTGRES_PASSWORD=local-ident -v "$vol:/var/lib/pgsql/16/data" "$image" \
    postgres -c config_file=/etc/postgresql/postgresql.conf >/dev/null
}
ready() { # wait for the real server: the init server never opens TCP
  for _ in $(seq 1 90); do
    docker exec "$name" pg_isready -q -h 127.0.0.1 -p 5432 2>/dev/null && return 0
    [ "$(docker inspect -f '{{.State.Running}}' "$name")" = true ] || return 1
    sleep 1
  done
  return 1
}
restart() { docker stop -t 30 "$name" >/dev/null; docker rm -v "$name" >/dev/null; start; ready; }
as() { # as <user> <role>: the role current_user reports, or "refused"
  docker exec -u "$1" "$name" psql -h /var/run/postgresql -U "$2" -d postgres -AtqXc 'SELECT current_user' 2>/dev/null \
    || echo refused
}
blocks() { docker exec "$name" grep -cxF '# --- BEGIN goat postgres-a-local ---' "$ident" || true; }

check "the image's first local rule is the peer map" 'local all all peer map=postgres-a-local' \
  "$(docker run --rm --entrypoint sh "$image" -c "grep -E '^local[[:space:]]' /etc/postgresql/pg_hba.conf | head -n 1 | tr -s ' '")"
check "the image's pg_hba.conf has no trust rule" 0 \
  "$(docker run --rm --entrypoint sh "$image" -c "grep -cE '^[^#]*[[:space:]]trust([[:space:]]|\$)' /etc/postgresql/pg_hba.conf || true")"

start
if ! ready; then docker logs "$name" 2>&1 | tail -n 20; echo "local-ident: a new data directory did not initialise"; exit 1; fi
check "the init files ran over the socket (database netbird exists)" 1 \
  "$(docker exec "$name" psql -h /var/run/postgresql -AtqXc "SELECT count(*) FROM pg_database WHERE datname = 'netbird'")"
check "one block in pg_ident.conf after initdb" 1 "$(blocks)"
docker exec "$name" psql -h /var/run/postgresql -AtqXc 'CREATE ROLE spire LOGIN' >/dev/null
check "postgres signs in as postgres" postgres "$(as postgres postgres)"
check "postgres signs in as another role" spire "$(as postgres spire)"
check "root signs in as postgres" postgres "$(as root postgres)"
check "a named uid outside the map is refused" refused "$(as nobody postgres)"
check "spire-server (uid 1000) is refused while no line maps it" refused "$(as 1000 spire)"

# Another writer's line in the same map, outside this block.
docker exec "$name" sh -c "printf '%s\n' '# --- BEGIN goat socket-peer ---' 'postgres-a-local spire-server spire' '# --- END goat socket-peer ---' >> $ident"
restart || { docker logs "$name" 2>&1 | tail -n 20; echo "local-ident: restart failed"; exit 1; }
check "a restart keeps one block" 1 "$(blocks)"
check "a restart keeps the other writer's line" 1 \
  "$(docker exec "$name" grep -cxF 'postgres-a-local spire-server spire' "$ident" || true)"
check "spire-server signs in as spire by that line" spire "$(as 1000 spire)"
check "spire-server cannot sign in as postgres" refused "$(as 1000 postgres)"

docker exec "$name" sh -c "grep -v -e 'goat postgres-a-local' -e '^postgres-a-local postgres all\$' -e '^postgres-a-local root all\$' $ident > $ident.t && cat $ident.t > $ident && rm $ident.t"
check "the block can be taken out (test setup)" 0 "$(blocks)"
restart || { docker logs "$name" 2>&1 | tail -n 20; echo "local-ident: restart failed"; exit 1; }
check "a missing block is written back at the next start" 1 "$(blocks)"
check "postgres signs in again" postgres "$(as postgres postgres)"

docker exec "$name" sh -c "echo '# --- BEGIN goat postgres-a-local ---' >> $ident"
docker stop -t 30 "$name" >/dev/null; docker rm -v "$name" >/dev/null; start
timeout 60 docker wait "$name" >/dev/null 2>&1 || true
check "a BEGIN marker without its END stops the start with exit 65" 65 "$(docker inspect -f '{{.State.ExitCode}}' "$name")"

if [ "$fails" -ne 0 ]; then echo "local-ident: $fails FAIL"; exit 1; fi
echo "local-ident: PASS"
