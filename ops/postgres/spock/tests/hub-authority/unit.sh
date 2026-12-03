#!/usr/bin/env bash
# Unit cases for the platform-admin guard (ADR 1205 D10,
# ops/postgres/spock/hub-authority/kratos.sql) in one postgres-spock
# container, no replication.
#
# The guard takes a node to be the hub only when its name is exactly
# goat.hub_site or exactly <goat.hub_site>_<database>: never a prefix, a
# suffix or a pattern. These cases check goat_is_hub_node, which both the
# local and the replicated path use, and a local grant at a Spock node whose
# name only starts with the hub's (<hub>_other), which must be refused.
#
# Usage (Linux Docker, CI):  IMAGE=postgres-spock:smoke ./unit.sh
#   UNIT_CONTAINER names the container (default hub-authority-unit-<pid>).

set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../../../../.." && pwd)"
IMAGE="${IMAGE:?set IMAGE to a postgres-spock image}"
C="${UNIT_CONTAINER:-hub-authority-unit-$$}"
GUARD="${GUARD_SQL:-$REPO/ops/postgres/spock/hub-authority/kratos.sql}"

cleanup() { docker rm -fv "$C" >/dev/null 2>&1 || true; }
trap cleanup EXIT
cleanup

docker run -d --name "$C" --network none -e POSTGRES_PASSWORD=unit-not-secret "$IMAGE" \
  postgres -c config_file=/etc/postgresql/postgresql.conf >/dev/null
for _ in $(seq 1 60); do
  docker exec "$C" pg_isready -h 127.0.0.1 -U postgres >/dev/null 2>&1 && break
  sleep 1
done
docker exec "$C" pg_isready -h 127.0.0.1 -U postgres >/dev/null

q() { # q <sql>   in database kratos
  docker exec -i "$C" psql -U postgres -d kratos -v ON_ERROR_STOP=1 -tAXq -c "$1"
}
# The image's init creates the kratos database (init/01-databases.sql).
[[ "$(docker exec "$C" psql -U postgres -tAXq -c "SELECT 1 FROM pg_database WHERE datname = 'kratos';")" == 1 ]] \
  || docker exec "$C" psql -U postgres -v ON_ERROR_STOP=1 -q -c "CREATE DATABASE kratos;"
q "CREATE EXTENSION IF NOT EXISTS spock;"
q "CREATE TABLE identities (id uuid PRIMARY KEY DEFAULT gen_random_uuid(), metadata_public jsonb);"
docker exec -i "$C" psql -U postgres -d kratos -v ON_ERROR_STOP=1 -q \
  -c "SET client_min_messages = warning;" -f - < "$GUARD"

fails=0
check() { # check <what> <got> <want>
  if [[ "$2" == "$3" ]]; then
    echo "  ok    $1 = $3"
  else
    echo "  FAIL  $1: got '$2', want '$3'"
    fails=$((fails + 1))
  fi
}
is_hub() { # is_hub <goat.hub_site> <node name>  -> t|f
  q "SET goat.hub_site = '$1'; SELECT goat_is_hub_node('$2');"
}

echo "== goat_is_hub_node, database kratos"
check "hub zagros_a, node zagros_a"            "$(is_hub zagros_a zagros_a)"            t
check "hub zagros_a, node zagros_a_kratos"     "$(is_hub zagros_a zagros_a_kratos)"     t
check "hub zagros_a, node zagros_a_other"      "$(is_hub zagros_a zagros_a_other)"      f
check "hub zagros_a, node zagros_a_kratos_b"   "$(is_hub zagros_a zagros_a_kratos_b)"   f
check "hub zagros_a, node zagros_a_hydra"      "$(is_hub zagros_a zagros_a_hydra)"      f
check "hub zagros_a, node zagros"              "$(is_hub zagros_a zagros)"              f
check "hub zagros_a, node x_zagros_a"          "$(is_hub zagros_a x_zagros_a)"          f
check "hub zagros_a, node zagrosXa (_ is no wildcard)" "$(is_hub zagros_a zagrosXa)"    f
check "hub zagros_%, node zagros_a (% is no wildcard)" "$(is_hub 'zagros_%' zagros_a)"  f
check "hub zagros, node zagros_a (a prefix is not the hub)" "$(is_hub zagros zagros_a)" f
check "hub unset, node zagros_a"               "$(is_hub '' zagros_a)"                  f
check "hub unset, node _kratos"                "$(is_hub '' _kratos)"                   f

grant() { # grant <goat.hub_site>  -> allowed | refused   (a local grant at this node)
  if q "SET goat.hub_site = '$1';
        INSERT INTO identities (metadata_public) VALUES ('{\"groups\":[\"PLATFORM-ADMIN\"]}');" >/dev/null 2>&1; then
    echo allowed
  else
    echo refused
  fi
}
node() { # node <name>   make <name> this database's only Spock node
  q "SELECT spock.node_drop(node_name, true) FROM spock.node;" >/dev/null
  q "SELECT spock.node_create('$1', 'host=unit dbname=kratos');" >/dev/null
}

echo "== a local grant of PLATFORM-ADMIN, by this site's node name"
node zagros_a_other
check "node zagros_a_other, hub zagros_a"  "$(grant zagros_a)"  refused
node zagros_a_kratos
check "node zagros_a_kratos, hub zagros_a" "$(grant zagros_a)"  allowed
check "node zagros_a_kratos, hub zagros"   "$(grant zagros)"    refused
node zagros_a
check "node zagros_a, hub zagros_a"        "$(grant zagros_a)"  allowed
check "node zagros_a, hub unset"           "$(grant '')"        refused

# The table copy of a reseed (ops/scripts/spock-reseed.py) writes through a
# client backend the sync worker opens: application_name <sub>_copy, the
# subscription's own role, an origin session set up, and no "spock apply"
# backend type. The guard takes the copy's rows to come from the
# subscription's provider only while goat_reseed_copy names the subscription
# and the role (a row only a superuser can write), and only for a session
# that is all of that. Here the database copytest subscribes to hubdb, whose
# node zagros_a is the hub; postgres is the subscription's role.
echo "== the table copy of a reseed, database copytest from hubdb"
docker exec "$C" psql -U postgres -v ON_ERROR_STOP=1 -q -c "CREATE DATABASE hubdb;" -c "CREATE DATABASE copytest;"
qd() { # qd <db> <sql>
  docker exec -i "$C" psql -U postgres -d "$1" -v ON_ERROR_STOP=1 -tAXq -c "$2"
}
for d in hubdb copytest; do
  qd "$d" "CREATE EXTENSION IF NOT EXISTS spock;"
  qd "$d" "CREATE TABLE identities (id uuid PRIMARY KEY DEFAULT gen_random_uuid(), metadata_public jsonb);"
done
docker exec -i "$C" psql -U postgres -d copytest -v ON_ERROR_STOP=1 -q \
  -c "SET client_min_messages = warning;" -f - < "$GUARD"
qd hubdb "SELECT spock.node_create('zagros_a', 'host=/var/run/postgresql dbname=hubdb user=postgres');" >/dev/null
qd copytest "SELECT spock.node_create('zagros_b', 'host=/var/run/postgresql dbname=copytest user=postgres');" >/dev/null
qd copytest "SELECT spock.sub_create(subscription_name := 'sub_a_to_b',
               provider_dsn := 'host=/var/run/postgresql dbname=hubdb user=postgres',
               replication_sets := ARRAY['default'], synchronize_data := false,
               synchronize_structure := false, forward_origins := ARRAY[]::text[]);" >/dev/null
qd copytest "SELECT pg_replication_origin_create('unit_copy');" >/dev/null
qd copytest "CREATE ROLE kratos_app NOLOGIN; GRANT SELECT, INSERT ON identities TO kratos_app;"

check "goat_reseed_copy is owned by postgres" \
  "$(qd copytest "SELECT pg_get_userbyid(relowner) FROM pg_class WHERE oid = to_regclass('public.goat_reseed_copy');")" postgres
check "goat_reseed_copy: no privilege for PUBLIC" \
  "$(qd copytest "SELECT count(*) FROM aclexplode((SELECT relacl FROM pg_class WHERE oid = to_regclass('public.goat_reseed_copy'))) WHERE grantee = 0;")" 0
forge() { # forge <role>: a marker written as <role> -> written | refused
  if qd copytest "SET ROLE $1; INSERT INTO goat_reseed_copy (sub_name, copy_user) VALUES ('sub_a_to_b', 'kratos_app');" >/dev/null 2>&1; then
    echo written
  else
    echo refused
  fi
}
check "a marker written by a role that is not a superuser" "$(forge kratos_app)" refused
check "a marker read by a role that is not a superuser" \
  "$(qd copytest "SET ROLE kratos_app; SELECT count(*) FROM goat_reseed_copy;" >/dev/null 2>&1 && echo read || echo refused)" refused

copy_grant() { # copy_grant <hub> <application_name> <origin: y|n>  -> kept | stripped | refused
  local setup="" id
  [[ "$3" == y ]] && setup="SELECT pg_replication_origin_session_setup('unit_copy');"
  if ! id="$(qd copytest "SET goat.hub_site = '$1'; SET application_name = '$2'; $setup
              INSERT INTO identities (metadata_public) VALUES ('{\"groups\":[\"PLATFORM-ADMIN\",\"OPS\"]}') RETURNING id;" 2>/dev/null)"; then
    echo refused; return
  fi
  id="$(printf '%s\n' "$id" | grep -E '^[0-9a-f-]{36}$')"
  [[ "$(qd copytest "SELECT metadata_public -> 'groups' ? 'PLATFORM-ADMIN' FROM identities WHERE id = '$id';")" == t ]] && echo kept || echo stripped
}
marker() { # marker <sub> <copy_user>: the one marker, or none for ''
  qd copytest "DELETE FROM goat_reseed_copy;" >/dev/null
  [[ -z "$1" ]] || qd copytest "INSERT INTO goat_reseed_copy (sub_name, copy_user) VALUES ('$1', '$2');" >/dev/null
}
marker sub_a_to_b postgres
check "copy from the hub, marker, role, name and origin all hold" "$(copy_grant zagros_a sub_a_to_b_copy y)" kept
check "copy from a provider that is not the hub"                  "$(copy_grant zagros_c sub_a_to_b_copy y)" stripped
check "the copy's name is not <sub>_copy"                         "$(copy_grant zagros_a sub_x_to_b_copy y)" stripped
check "no origin session: a local write at a node not the hub"    "$(copy_grant zagros_a sub_a_to_b_copy n)" refused
marker sub_a_to_b replicator
check "the marker names another role"                             "$(copy_grant zagros_a sub_a_to_b_copy y)" stripped
marker sub_x_to_b postgres
check "the marker names another subscription"                     "$(copy_grant zagros_a sub_a_to_b_copy y)" stripped
marker "" ""
check "no marker"                                                 "$(copy_grant zagros_a sub_a_to_b_copy y)" stripped
check "each stripped copy grant is logged, reason not_hub" \
  "$(qd copytest "SELECT count(*) || ' ' || string_agg(DISTINCT reason || ':' || origin, ',' ORDER BY reason || ':' || origin) FROM goat_ceiling_refused;")" "5 not_hub:unknown,not_hub:zagros_a"

# A session that is not a superuser cannot read the marker: even one whose
# role the marker names, with the copy's name and an origin session, is not
# taken for the copy.
qd copytest "CREATE ROLE copy_login LOGIN; GRANT SELECT, INSERT ON identities TO copy_login;
             GRANT EXECUTE ON FUNCTION pg_replication_origin_session_setup(text) TO copy_login;"
marker sub_a_to_b copy_login
check "copy_login connects and sets up the origin session" \
  "$(docker exec -i "$C" psql -U copy_login -d copytest -tAXq -c "SELECT pg_replication_origin_session_setup('unit_copy'); SELECT session_user;" 2>&1 | tail -n1)" copy_login
nsu="$(docker exec -i "$C" psql -U copy_login -d copytest -tAXq -c "SET goat.hub_site = 'zagros_a'; SET application_name = 'sub_a_to_b_copy';
       SELECT pg_replication_origin_session_setup('unit_copy');
       INSERT INTO identities (metadata_public) VALUES ('{\"groups\":[\"PLATFORM-ADMIN\"]}') RETURNING id;" 2>/dev/null | grep -E '^[0-9a-f-]{36}$' || true)"
if [[ -n "$nsu" ]] && [[ "$(qd copytest "SELECT metadata_public -> 'groups' ? 'PLATFORM-ADMIN' FROM identities WHERE id = '$nsu';")" == t ]]; then
  nsu=kept
else
  nsu="not kept"
fi
check "a session that is not a superuser, the marker naming its role" "$nsu" "not kept"

if (( fails > 0 )); then
  echo "== $fails case(s) failed"
  exit 1
fi
echo "== all cases passed"
