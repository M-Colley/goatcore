#!/usr/bin/env bash
# spire-server's datastore over postgres-a's Unix socket
# (ops/ansible/roles/spire/tasks/datastore-socket.yml), on postgres-a and
# spire-server as ops/compose/mgmt-host/docker-compose.yml and
# docker-compose.spire.yml define them (derive.py keeps what matters here).
# Checks:
#   - `up spire-server` on a new project starts postgres-a first, so the
#     postgres-a-run volume is owned by postgres (uid 26); a spire-server
#     started with --no-deps leaves it owned by root until postgres-a's
#     container is created, which gives the still-empty volume postgres's
#     owner; a volume that is root-owned and not empty keeps its owner,
#     postgres-a cannot start on it, and the role's tasks (datastore-socket.yml,
#     run with ansible-playbook) refuse it at the volume owner check, before
#     the socket-peer block;
#   - an image whose pg_hba.conf has `local all all trust`: the role refuses
#     it at the image check, naming it, before spire-server's ident line;
#   - on the volume postgres-a created, the role's tasks write the socket-peer
#     block (through ops/ansible/files/postgres-a-hba.py), spire-server's line
#     in pg_ident.conf; the image's `local all all peer map=postgres-a-local`
#     is the first local rule loaded; postgres (uid 26) and root log in as
#     postgres over the socket, spire-server's uid logs in as spire and is
#     refused as postgres, and an OS user the map does not name is refused;
#   - with the socket-identity block's rule (`local all all peer
#     map=goat-socket`) and a password line for another role above the image's
#     rule, the role's checks pass and its block maps spire-server in both
#     maps: spire-server's uid logs in as spire and is refused as postgres,
#     root is refused, postgres logs in;
#   - postgres-a recreated, before any play runs again: spire-server's uid is
#     still refused as postgres;
#   - spire-server, configured with the role's socket connection string, is
#     healthy, and its session in pg_stat_activity is user spire over the socket.
#
# When IMAGE has no passwd entry for uid 1000, postgres-a gets a copy of the
# image's /etc/passwd with spire-server:x:1000:61000 added, the entry the
# image carries for spire_datastore_socket. When IMAGE's pg_hba.conf still has
# `local all all trust`, the refusal is checked on IMAGE and the rest runs on a
# stand-in made from it: the peer rule in place of the trust line, and OS
# users postgres and root mapped in the pg_ident.conf initdb writes, the
# shape the image carries for spire_datastore_socket. When IMAGE has the peer
# rule, the refusal is checked on a stand-in with the trust line in its place
# and the rest runs on IMAGE.
#
# Needs ansible-playbook and sudo (the role reads the volume's owner on the host).
#
#   IMAGE=ghcr.io/usareur-af/postgres-spock@sha256:<digest> ./run.sh

set -euo pipefail
cd "$(dirname "$0")"
HERE="$(pwd)"
ROOT="$(cd ../../../../.. && pwd)"

IMAGE="${IMAGE:?set IMAGE to a postgres-spock image}"
P="spire-socket-$$"
WORK="$(mktemp -d)"
FAILS=0
PG="$P-postgres-a"
SPIRE="$P-spire-server"

cleanup() {
  for proj in "$P" "$P-nodeps" "$P-trust"; do
    if [ -f "$WORK/$proj.json" ]; then
      docker compose -f "$WORK/$proj.json" down -v --remove-orphans >/dev/null 2>&1 || true
    fi
  done
  docker rm -fv "$P-standin" >/dev/null 2>&1 || true
  docker rmi "$P-image:standin" "$P-image:trust" >/dev/null 2>&1 || true
  rm -rf "$WORK"
}
trap cleanup EXIT

expect() { # expect <what> <got> <want>
  if [ "$2" = "$3" ]; then echo "PASS $1"; else echo "FAIL $1: got [$2], want [$3]"; FAILS=$((FAILS + 1)); fi
}

# The connection string the role renders with spire_datastore_socket true
# (roles/spire/templates/server.conf.j2).
cat > "$WORK/server.conf" <<'CONF'
server {
    bind_address = "0.0.0.0"
    bind_port = "8081"
    trust_domain = "zagros.example.org"
    data_dir = "/opt/spire/data/server"
    log_level = "INFO"
}
plugins {
    DataStore "sql" {
        plugin_data {
            database_type     = "postgres"
            connection_string = "dbname=spire user=spire host=/run/postgresql sslmode=disable"
        }
    }
    NodeAttestor "join_token" {
        plugin_data {}
    }
    KeyManager "memory" {
        plugin_data {}
    }
}
CONF
chmod 0644 "$WORK/server.conf"

PASSWD_ARG=""
if ! docker run --rm --entrypoint getent "$IMAGE" passwd 1000 >/dev/null 2>&1; then
  docker run --rm --entrypoint cat "$IMAGE" /etc/passwd > "$WORK/passwd"
  echo "spire-server:x:1000:61000::/nonexistent:/usr/sbin/nologin" >> "$WORK/passwd"
  chmod 0644 "$WORK/passwd"
  PASSWD_ARG="$WORK/passwd"
  echo "NOTE $IMAGE has no passwd entry for uid 1000; postgres-a gets one added"
fi

standin() { # standin <tag> <script>: IMAGE with <script> run in it as root, its user, entrypoint and cmd kept
  docker run --name "$P-standin" -u 0 --entrypoint sh "$IMAGE" -c "$2"
  docker commit \
    --change "USER $(docker inspect -f '{{.Config.User}}' "$IMAGE")" \
    --change "ENTRYPOINT $(docker inspect -f '{{json .Config.Entrypoint}}' "$IMAGE")" \
    --change "CMD $(docker inspect -f '{{json .Config.Cmd}}' "$IMAGE")" \
    "$P-standin" "$P-image:$1" >/dev/null
  docker rm -v "$P-standin" >/dev/null
}
if docker run --rm --entrypoint grep "$IMAGE" -qE '^\s*local\s+all\s+all\s+trust(\s|$)' /etc/postgresql/pg_hba.conf; then
  TRUST_IMAGE="$IMAGE"
  standin standin '
    set -e
    sed -i -E "s/^\s*local\s+all\s+all\s+trust(\s.*)?$/local all all peer map=postgres-a-local/" /etc/postgresql/pg_hba.conf
    printf "%s\n" "postgres-a-local postgres all" "postgres-a-local root all" >> "$(pg_config --sharedir)/pg_ident.conf.sample"'
  IMAGE="$P-image:standin"
  echo "NOTE $TRUST_IMAGE has local all all trust; after its refusal the probe runs on a stand-in with the peer rule"
else
  standin trust '
    set -e
    sed -i -E "s/^\s*local\s+all\s+all\s+peer\s+map=postgres-a-local(\s.*)?$/local all all trust/" /etc/postgresql/pg_hba.conf
    grep -qx "local all all trust" /etc/postgresql/pg_hba.conf'
  TRUST_IMAGE="$P-image:trust"
  echo "NOTE $IMAGE has the peer rule; the refusal is checked on a stand-in with local all all trust in its place"
fi

derive() { # derive <project> [postgres-a image]
  env -i PATH="$PATH" HOME="${HOME:-/tmp}" \
    POSTGRES_SUPERUSER_PASSWORD=probe-superuser-password POSTGRES_SPOCK_IMAGE="${2:-$IMAGE}" \
    SIGNAL_SERVER_IMAGE="$IMAGE" MGMT_HOST_BOOTSTRAP_IMAGE="$IMAGE" SPIRE_DB_PASSWORD=unused \
    SPIRE_DATASTORE_SOCKET_VOLUME=postgres-a-run \
    docker compose --project-directory "$WORK" -p "$1" \
      -f "$ROOT/ops/compose/mgmt-host/docker-compose.yml" \
      -f "$ROOT/ops/compose/mgmt-host/docker-compose.spire.yml" config --format json 2>/dev/null |
    python3 "$HERE/derive.py" "$1" "$WORK/server.conf" ${PASSWD_ARG:+"$PASSWD_ARG"} > "$WORK/$1.json"
}
wait_ready() { # wait_ready <postgres-a container>
  for _ in $(seq 1 60); do
    if docker exec "$1" psql -U postgres -tAXc 'SELECT 1' >/dev/null 2>&1; then return 0; fi
    sleep 1
  done
  return 1
}
volume_owner() { # volume_owner <project>
  docker run --rm -v "$1_postgres-a-run:/v" --entrypoint stat "$IMAGE" -c %u /v
}

# roles/spire/tasks/datastore-socket.yml with spire_datastore_socket true,
# against the container named; prints the play's output, exits with its status.
role_checks() { # role_checks <postgres-a container>
  ln -sfn "$ROOT/ops/ansible/files" "$WORK/files"
  cat > "$WORK/play.yml" <<PLAY
- hosts: localhost
  connection: local
  gather_facts: false
  become: true
  vars:
    role_path: $ROOT/ops/ansible/roles/spire
    spire_datastore_socket: true
    spire_container_uid: 1000
    spire_db_user: spire
    postgres_a_uid: 26
    postgres_a_container: $1
  tasks:
    - ansible.builtin.include_tasks: $ROOT/ops/ansible/roles/spire/tasks/datastore-socket.yml
PLAY
  ANSIBLE_NOCOLOR=1 ansible-playbook -i localhost, "$WORK/play.yml" 2>&1
}

# --- Who owns the volume ---------------------------------------------------
derive "$P-nodeps"
docker compose -f "$WORK/$P-nodeps.json" up -d --no-deps spire-server >/dev/null 2>&1 || true
expect "spire-server started alone leaves the volume owned by root" "$(volume_owner "$P-nodeps")" "0"
# Docker gives an empty volume the owner of the image's directory when a
# container that has it mounts the volume; spire-server writes nothing there.
docker compose -f "$WORK/$P-nodeps.json" create postgres-a >/dev/null 2>&1 || true
expect "postgres-a's create gives the still-empty volume postgres's owner" "$(volume_owner "$P-nodeps")" "26"
docker compose -f "$WORK/$P-nodeps.json" down -v >/dev/null 2>&1

# A volume that is root-owned and not empty when postgres-a mounts it keeps
# its owner: the case the role's owner check refuses.
derive "$P-nodeps"
docker compose -f "$WORK/$P-nodeps.json" up -d --no-deps spire-server >/dev/null 2>&1 || true
docker run --rm -u 0 -v "$P-nodeps_postgres-a-run:/v" --entrypoint touch "$IMAGE" /v/stray
docker compose -f "$WORK/$P-nodeps.json" up -d --no-deps postgres-a >/dev/null 2>&1 || true
sleep 5
expect "a root-owned volume that is not empty stays root-owned" "$(volume_owner "$P-nodeps")" "0"
expect "postgres-a cannot start on it" \
  "$(docker logs "$P-nodeps-postgres-a" 2>&1 | grep -c 'could not create lock file "/run/postgresql/' | sed 's/^[1-9][0-9]*$/yes/')" "yes"
if OUT="$(role_checks "$P-nodeps-postgres-a")"; then R=0; else R=$?; fi
expect "the role refuses it" "$R" "2"
expect "by the volume owner check, naming uid 0" \
  "$(echo "$OUT" | grep -c 'postgres-a-run volume .* is owned by uid 0, not 26' | sed 's/^[1-9][0-9]*$/yes/')" "yes"
expect "before the socket-peer block is written" "$(echo "$OUT" | grep -c "spire-server's line in pg_ident.conf" || true)" "0"
docker compose -f "$WORK/$P-nodeps.json" down -v >/dev/null 2>&1

# --- An image whose pg_hba.conf trusts the socket -----------------------------
derive "$P-trust" "$TRUST_IMAGE"
docker compose -f "$WORK/$P-trust.json" up -d spire-server >/dev/null 2>&1 || true
wait_ready "$P-trust-postgres-a" || true
if OUT="$(role_checks "$P-trust-postgres-a")"; then R=0; else R=$?; fi
expect "the role refuses an image whose pg_hba.conf has local all all trust" "$R" "2"
expect "at the image check, naming the image" \
  "$(echo "$OUT" | grep -c "pg_hba.conf in postgres-a's image sha256:[0-9a-f]* does not start its local rules" | sed 's/^[1-9][0-9]*$/yes/')" "yes"
expect "before spire-server's ident line is written" "$(echo "$OUT" | grep -c "spire-server's line in pg_ident.conf" || true)" "0"
docker compose -f "$WORK/$P-trust.json" down -v >/dev/null 2>&1

derive "$P"
docker compose -f "$WORK/$P.json" up -d spire-server >/dev/null 2>&1 || true
expect "up spire-server starts postgres-a first: the volume is owned by uid 26" "$(volume_owner "$P")" "26"
wait_ready "$PG" || true

q() { docker exec "$PG" psql -U postgres -d postgres -tAXq -c "$1"; }
q "CREATE ROLE spire LOGIN" >/dev/null
q "CREATE DATABASE spire OWNER spire" >/dev/null

# --- The socket-peer block, written by the role's tasks -----------------
if OUT="$(role_checks "$PG")"; then R=0; else R=$?; fi
expect "the role's checks pass and its tasks run" "$R" "0"
[ "$R" = 0 ] || echo "$OUT" | tail -20
HBA="$(q 'SHOW hba_file')"
IDENT="$(q 'SHOW ident_file')"
expect "the image's peer rule is the first local rule loaded" \
  "$(q "SELECT array_to_string(database, ',') || ' ' || array_to_string(user_name, ',') || ' ' || auth_method || ' ' || array_to_string(options, ' ') FROM pg_hba_file_rules WHERE type = 'local' ORDER BY line_number LIMIT 1")" \
  "all all peer map=postgres-a-local"
expect "the role adds no line to pg_hba.conf" "$(docker exec "$PG" grep -c 'goat socket-peer' "$HBA" || true)" "0"
expect "its ident line names spire-server" \
  "$(docker exec "$PG" grep -cxF 'postgres-a-local spire-server spire' "$IDENT")" "1"

in_pg() { # in_pg <uid> <role> -> ok <user>, or the refusal
  local out
  if out="$(docker exec -u "$1" "$PG" psql -h /run/postgresql -U "$2" -d postgres -tAXc 'SELECT current_user' 2>&1)"; then
    echo "ok $out"
  else
    echo "$out" | grep -o 'Peer authentication failed for user "[^"]*"' | head -1
  fi
}
on_volume() { # on_volume <uid> <role> -> the same, from another container on the volume
  local out
  if out="$(docker run --rm -u "$1" -v "${P}_postgres-a-run:/run/postgresql" --entrypoint psql "$IMAGE" \
      -h /run/postgresql -U "$2" -d postgres -tAXc 'SELECT current_user' 2>&1)"; then
    echo "ok $out"
  else
    echo "$out" | grep -o 'Peer authentication failed for user "[^"]*"' | head -1
  fi
}
expect "postgres (uid 26) logs in as postgres" "$(in_pg 26 postgres)" "ok postgres"
expect "root logs in as postgres" "$(in_pg 0 postgres)" "ok postgres"
expect "spire-server's uid logs in as spire" "$(on_volume 1000 spire)" "ok spire"
expect "spire-server's uid is refused as postgres" "$(on_volume 1000 postgres)" \
  'Peer authentication failed for user "postgres"'
expect "an OS user the map does not name (daemon, uid 2) is refused as postgres" "$(on_volume 2 postgres)" \
  'Peer authentication failed for user "postgres"'

# --- Under goat's socket-identity rule, with a password line above it -------
# The lines tasks/postgres-a-hba.yml's socket-identity block keeps
# (`local all all peer map=goat-socket`, `goat-socket postgres all`) and a
# `local` block password line for another role, above the image's rule.
docker exec -u 0 "$PG" sh -c "
  sed -i -E 's/^(\s*local\s+all\s+all\s+peer\s+map=postgres-a-local)/local postgres probe scram-sha-256\nlocal all all peer map=goat-socket\n\1/' '$HBA'
  echo 'goat-socket postgres all' >> '$IDENT'"
q "SELECT pg_reload_conf()" >/dev/null
expect "the socket-identity rule is loaded above the image's" \
  "$(q "SELECT string_agg(auth_method || coalesce(' ' || array_to_string(options, ' '), ''), ',' ORDER BY line_number) FROM pg_hba_file_rules WHERE type = 'local' AND 'all' = ANY(user_name)")" \
  "peer map=goat-socket,peer map=postgres-a-local"
if OUT="$(role_checks "$PG")"; then R=0; else R=$?; fi
expect "the role's checks pass under it and write spire-server's goat-socket line" "$R" "0"
[ "$R" = 0 ] || echo "$OUT" | tail -20
expect "spire-server's line is in the goat-socket map" \
  "$(docker exec "$PG" grep -cxF 'goat-socket spire-server spire' "$IDENT")" "1"
expect "under it, spire-server's uid logs in as spire" "$(on_volume 1000 spire)" "ok spire"
expect "under it, spire-server's uid is refused as postgres" "$(on_volume 1000 postgres)" \
  'Peer authentication failed for user "postgres"'
expect "under it, root is refused as postgres" "$(in_pg 0 postgres)" 'Peer authentication failed for user "postgres"'
expect "under it, postgres (uid 26) logs in as postgres" "$(in_pg 26 postgres)" "ok postgres"

# --- postgres-a recreated: the image's pg_hba.conf comes back ----------------
docker compose -f "$WORK/$P.json" up -d --no-deps --force-recreate postgres-a >/dev/null 2>&1
wait_ready "$PG" || true
expect "postgres-a recreated: spire-server's uid is still refused as postgres" "$(on_volume 1000 postgres)" \
  'Peer authentication failed for user "postgres"'
expect "postgres-a recreated: root still logs in as postgres" "$(in_pg 0 postgres)" "ok postgres"

# --- spire-server on the socket ---------------------------------------------
docker restart "$SPIRE" >/dev/null
HEALTH=""
for _ in $(seq 1 30); do
  if docker exec "$SPIRE" /opt/spire/bin/spire-server healthcheck >/dev/null 2>&1; then HEALTH=ok; break; fi
  sleep 2
done
expect "spire-server is healthy on the socket connection" "$HEALTH" "ok"
expect "its sessions are user spire, every one over the socket" \
  "$(q "SELECT count(*) > 0 AND bool_and(client_port = -1) FROM pg_stat_activity WHERE usename = 'spire' AND datname = 'spire'")" "t"
if [ "$HEALTH" != ok ]; then docker logs --tail 20 "$SPIRE" 2>&1 || true; fi

if [ "$FAILS" -gt 0 ]; then echo "$FAILS failed"; exit 1; fi
echo "all passed"
