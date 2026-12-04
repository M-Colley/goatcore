#!/usr/bin/env bash
# Unit cases for the platform-admin guard (ADR 1205 D10,
# ops/postgres/spock/hub-authority/kratos.sql) in one postgres-spock
# container, no replication.
#
# The guard takes a node to be the hub only when its name is exactly
# the hub's name or exactly <hub>_<database>, the hub's name read from the
# installer-only table goat_hub_site: never a prefix, a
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
sethub() { # sethub <hub name or empty>   as ory-narrow-repset writes goat_hub_site
  q "DELETE FROM goat_hub_site; INSERT INTO goat_hub_site (name) SELECT '$1' WHERE '$1' <> '';" >/dev/null
}
is_hub() { # is_hub <hub name> <node name>  -> t|f
  sethub "$1"; q "SELECT goat_is_hub_node('$2');"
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

grant() { # grant <hub name>  -> allowed | refused   (a local grant at this node)
  sethub "$1"
  if q "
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

echo "== owner-only edits (ADR 1205 D6), database kratos"
# Kratos's columns this part reads, and its credential table.
q "ALTER TABLE identities ADD COLUMN traits jsonb, ADD COLUMN metadata_admin jsonb, ADD COLUMN state text DEFAULT 'active';
   CREATE TABLE identity_credentials (id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
     identity_id uuid NOT NULL, identity_credential_type_id integer NOT NULL);
   CREATE TABLE identity_credential_identifiers (id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
     identity_credential_id uuid NOT NULL REFERENCES identity_credentials (id) ON DELETE CASCADE, identifier text);"
docker exec -i "$C" psql -U postgres -d kratos -v ON_ERROR_STOP=1 -q \
  -c "SET client_min_messages = warning;" -f - < "$GUARD"
sethub zagros_a
try() { # try <sql>  -> allowed | refused: <owner>: <what was refused>
  local err
  if err=$(q "$1" 2>&1 >/dev/null); then echo allowed; else err=${err%%$'\n'*}; err=${err#*is owned by }; echo "refused: ${err%% is refused at *}"; fi
}
X=11111111-1111-4111-8111-111111111111
N=22222222-2222-4222-8222-222222222222
mk() { # mk <id> <owner_site or empty>  a fresh identity holding credential types 1 and 2 (written as the apply would)
  q "SET session_replication_role = replica;
     DELETE FROM identity_credentials WHERE identity_id = '$1'; DELETE FROM identities WHERE id = '$1';
     INSERT INTO identities (id, traits, metadata_public, metadata_admin)
       VALUES ('$1', '{\"name\":\"n\"}', '{\"groups\":[\"g1\",\"g2\"],\"k\":1}',
               $( [[ -n "$2" ]] && echo "'{\"owner_site\":\"$2\"}'" || echo NULL ));
     INSERT INTO identity_credentials (identity_id, identity_credential_type_id) VALUES ('$1', 1), ('$1', 2);" >/dev/null
}
node zagros_b_kratos
q "INSERT INTO identities (id, traits) VALUES ('$N', '{}');"
check "a local create is stamped with this site" "$(q "SELECT metadata_admin->>'owner_site' FROM identities WHERE id = '$N';")" zagros_b
mk "$X" zagros_a
check "non-owner: traits"                "$(try "UPDATE identities SET traits = '{\"name\":\"m\"}' WHERE id = '$X';")" "refused: zagros_a: a change of traits"
check "non-owner: metadata_admin"        "$(try "UPDATE identities SET metadata_admin = '{\"owner_site\":\"zagros_b\"}' WHERE id = '$X';")" "refused: zagros_a: a change of metadata_admin"
check "non-owner: metadata_public key"   "$(try "UPDATE identities SET metadata_public = '{\"groups\":[\"g1\",\"g2\"],\"k\":2}' WHERE id = '$X';")" "refused: zagros_a: a change of metadata_public"
check "non-owner: a group added"         "$(try "UPDATE identities SET metadata_public = '{\"groups\":[\"g1\",\"g2\",\"g3\"],\"k\":1}' WHERE id = '$X';")" "refused: zagros_a: adding a group"
check "non-owner: PLATFORM-ADMIN added"  "$(try "UPDATE identities SET metadata_public = '{\"groups\":[\"g1\",\"g2\",\"PLATFORM-ADMIN\"],\"k\":1}' WHERE id = '$X';")" "refused: zagros_a: adding a group"
check "non-owner: a group removed"       "$(try "UPDATE identities SET metadata_public = '{\"groups\":[\"g1\"],\"k\":1}' WHERE id = '$X';")" allowed
check "non-owner: state and the same row" "$(try "UPDATE identities SET state = 'inactive', traits = traits, metadata_admin = metadata_admin WHERE id = '$X';")" allowed
check "non-owner: traits under replica (the apply)" "$(try "SET session_replication_role = replica; UPDATE identities SET traits = '{\"name\":\"from a\"}' WHERE id = '$X';")" allowed
check "non-owner: every credential saved again (Kratos's save)" \
  "$(try "BEGIN; DELETE FROM identity_credentials WHERE identity_id = '$X';
          INSERT INTO identity_credentials (identity_id, identity_credential_type_id) VALUES ('$X', 1), ('$X', 2); COMMIT;")" allowed
check "non-owner: a credential type removed" \
  "$(try "BEGIN; DELETE FROM identity_credentials WHERE identity_id = '$X';
          INSERT INTO identity_credentials (identity_id, identity_credential_type_id) VALUES ('$X', 1); COMMIT;")" "refused: zagros_a: removing a credential"
check "non-owner: a credential type removed, under replica" \
  "$(try "SET session_replication_role = replica; DELETE FROM identity_credentials WHERE identity_id = '$X' AND identity_credential_type_id = 2;")" allowed
mk "$X" zagros_a
check "non-owner: the identity deleted with its credentials" \
  "$(try "BEGIN; DELETE FROM identity_credentials WHERE identity_id = '$X'; DELETE FROM identities WHERE id = '$X'; COMMIT;")" allowed
mk "$X" zagros_b
check "owner (node zagros_b_kratos): traits"           "$(try "UPDATE identities SET traits = '{\"name\":\"m\"}' WHERE id = '$X';")" allowed
check "owner: a group added"                           "$(try "UPDATE identities SET metadata_public = '{\"groups\":[\"g3\"]}' WHERE id = '$X';")" allowed
check "owner: a credential type removed"               "$(try "DELETE FROM identity_credentials WHERE identity_id = '$X' AND identity_credential_type_id = 2;")" allowed
mk "$X" ""
check "no owner_site (the hub's), at zagros_b: traits" "$(try "UPDATE identities SET traits = '{\"name\":\"m\"}' WHERE id = '$X';")" "refused: zagros_a: a change of traits"
node zagros_b_other
mk "$X" zagros_b
check "node zagros_b_other is not owner zagros_b"      "$(try "UPDATE identities SET traits = '{\"name\":\"m\"}' WHERE id = '$X';")" "refused: zagros_b: a change of traits"
node zagros_a
check "hub, owner zagros_b: PLATFORM-ADMIN added"      "$(try "UPDATE identities SET metadata_public = '{\"groups\":[\"g1\",\"g2\",\"PLATFORM-ADMIN\"],\"k\":1}' WHERE id = '$X';")" allowed
check "hub, owner zagros_b: another group added"       "$(try "UPDATE identities SET metadata_public = '{\"groups\":[\"g1\",\"g2\",\"PLATFORM-ADMIN\",\"g9\"],\"k\":1}' WHERE id = '$X';")" "refused: zagros_b: adding a group"
check "hub, owner zagros_b: traits"                    "$(try "UPDATE identities SET traits = '{\"name\":\"h\"}' WHERE id = '$X';")" "refused: zagros_b: a change of traits"
mk "$X" ""
check "hub, no owner_site: traits"                     "$(try "UPDATE identities SET traits = '{\"name\":\"h\"}' WHERE id = '$X';")" allowed

echo "== owner-only: SQL NULL, jsonb null and {} metadata read alike"
# Kratos reads an absent metadata column as JSON null and writes it back as
# jsonb 'null' on its next save of the row, so a column goes SQL NULL ->
# 'null' with no change made.
mkm() { # mkm <id> <metadata_public sql> <metadata_admin sql>   written as the apply would
  q "SET session_replication_role = replica;
     DELETE FROM identity_credentials WHERE identity_id = '$1'; DELETE FROM identities WHERE id = '$1';
     INSERT INTO identities (id, traits, metadata_public, metadata_admin) VALUES ('$1', '{\"name\":\"n\"}', $2, $3);" >/dev/null
}
node zagros_b_kratos
mkm "$X" "'null'" "'{\"owner_site\":\"zagros_a\"}'"
check "non-owner, metadata_public null: state changed (a revocation)" \
  "$(try "UPDATE identities SET state = 'inactive' WHERE id = '$X';")" allowed
mkm "$X" NULL "'{\"owner_site\":\"zagros_a\"}'"
check "non-owner, metadata_public NULL saved as null" \
  "$(try "UPDATE identities SET metadata_public = 'null' WHERE id = '$X';")" allowed
mkm "$X" "'null'" "'{\"owner_site\":\"zagros_a\"}'"
check "non-owner, metadata_public null saved as {}" \
  "$(try "UPDATE identities SET metadata_public = '{}' WHERE id = '$X';")" allowed
check "non-owner, metadata_public null: a group added" \
  "$(try "UPDATE identities SET metadata_public = '{\"groups\":[\"g1\"]}' WHERE id = '$X';")" "refused: zagros_a: adding a group"
mkm "$X" NULL NULL
check "non-owner, legacy metadata_admin NULL saved as null (the hub's)" \
  "$(try "UPDATE identities SET metadata_admin = 'null', metadata_public = 'null' WHERE id = '$X';")" allowed
mkm "$X" NULL "'null'"
check "non-owner, metadata_admin null saved as {}" \
  "$(try "UPDATE identities SET metadata_admin = '{}' WHERE id = '$X';")" allowed
check "non-owner, metadata_admin null: an owner_site written" \
  "$(try "UPDATE identities SET metadata_admin = '{\"owner_site\":\"zagros_b\"}' WHERE id = '$X';")" "refused: zagros_a: a change of metadata_admin"

echo "== owner-only: groups hold strings only"
mkm "$X" "'{\"groups\":[{\"a\":1,\"b\":2}]}'" "'{\"owner_site\":\"zagros_a\"}'"
check "non-owner: an object element narrowed" \
  "$(try "UPDATE identities SET metadata_public = '{\"groups\":[{\"a\":1}]}' WHERE id = '$X';")" "refused: zagros_a: a change of metadata_public"
mkm "$X" "'{\"groups\":[[\"X\",\"Y\"]]}'" "'{\"owner_site\":\"zagros_a\"}'"
check "non-owner: an array element narrowed" \
  "$(try "UPDATE identities SET metadata_public = '{\"groups\":[[\"X\"]]}' WHERE id = '$X';")" "refused: zagros_a: a change of metadata_public"

echo "== owner_site moves only by goat_transfer_owner (D5)"
q "SET session_replication_role = replica; DELETE FROM identities WHERE id = '$N';" >/dev/null
q "INSERT INTO identities (id, traits, metadata_admin) VALUES ('$N', '{}', '{\"owner_site\":\"zagros_c\",\"k\":1}');"
check "a local create naming another owner is stamped with this site" \
  "$(q "SELECT metadata_admin->>'owner_site' || ' ' || (metadata_admin->>'k') FROM identities WHERE id = '$N';")" "zagros_b 1"
q "SET session_replication_role = replica; DELETE FROM identities WHERE id = '$N';" >/dev/null
q "INSERT INTO identities (id, traits, metadata_admin) VALUES ('$N', '{}', '{\"owner_site\":\"\"}');"
check "a local create with an empty owner_site is stamped" \
  "$(q "SELECT metadata_admin->>'owner_site' FROM identities WHERE id = '$N';")" zagros_b
mk "$X" zagros_b
check "owner: metadata_admin dropped (a PUT without it) keeps owner_site" \
  "$(try "UPDATE identities SET metadata_admin = NULL WHERE id = '$X';") $(q "SELECT metadata_admin->>'owner_site' FROM identities WHERE id = '$X';")" "allowed zagros_b"
check "owner: owner_site emptied keeps it" \
  "$(try "UPDATE identities SET metadata_admin = '{\"owner_site\":\"\",\"k\":2}' WHERE id = '$X';") $(q "SELECT (metadata_admin->>'owner_site') || ' ' || (metadata_admin->>'k') FROM identities WHERE id = '$X';")" "allowed zagros_b 2"
check "owner: another metadata_admin key changed" \
  "$(try "UPDATE identities SET metadata_admin = '{\"owner_site\":\"zagros_b\",\"k\":3}' WHERE id = '$X';")" allowed
check "owner: owner_site changed by an update" \
  "$(try "UPDATE identities SET metadata_admin = '{\"owner_site\":\"zagros_c\"}' WHERE id = '$X';")" "refused: zagros_b: moving owner_site to zagros_c"
check "owner: goat_transfer_owner moves it" \
  "$(try "SELECT goat_transfer_owner('$X', 'zagros_c');") $(q "SELECT (metadata_admin->>'owner_site') || ' ' || (metadata_admin->>'k') FROM identities WHERE id = '$X';")" "allowed zagros_c 3"
check "non-owner: goat_transfer_owner refused" \
  "$(try "SELECT goat_transfer_owner('$X', 'zagros_b');")" "refused: zagros_c: a change of metadata_admin"
mk "$X" ""
node zagros_a
check "hub, no owner_site: owner_site written as the hub's own name" \
  "$(try "UPDATE identities SET metadata_admin = '{\"owner_site\":\"zagros_a\"}' WHERE id = '$X';")" allowed
mk "$X" ""
check "hub, no owner_site: owner_site written as another site" \
  "$(try "UPDATE identities SET metadata_admin = '{\"owner_site\":\"zagros_b\"}' WHERE id = '$X';")" "refused: zagros_a: moving owner_site to zagros_b"

echo "== goat_owner_assert (goat_identity_resave's check, M2)"
node zagros_b_kratos
mk "$X" zagros_a
check "non-owner: refused"  "$(try "SELECT goat_owner_assert('$X', 'a resave');")" "refused: zagros_a: a resave"
mk "$X" zagros_b
check "owner: allowed"      "$(try "SELECT goat_owner_assert('$X', 'a resave');")" allowed

echo "== a role without access to schema spock, and an empty search_path (M4)"
q "DO \$\$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'unit_app') THEN CREATE ROLE unit_app; END IF; END \$\$;
   GRANT USAGE ON SCHEMA public TO unit_app;
   GRANT SELECT, INSERT, UPDATE, DELETE ON identities, identity_credentials TO unit_app;
   REVOKE ALL ON SCHEMA spock FROM PUBLIC, unit_app;" >/dev/null
mk "$X" zagros_b
check "unit_app at the owner: traits"  "$(try "SET ROLE unit_app; UPDATE identities SET traits = '{\"name\":\"r\"}' WHERE id = '$X';")" allowed
mk "$X" zagros_a
check "unit_app at a non-owner: traits" "$(try "SET ROLE unit_app; UPDATE identities SET traits = '{\"name\":\"r\"}' WHERE id = '$X';")" "refused: zagros_a: a change of traits"
check "unit_app: a create is stamped"  "$(q "SET ROLE unit_app; DELETE FROM identities WHERE id = '$N';
   INSERT INTO identities (id, traits) VALUES ('$N', '{}'); SELECT metadata_admin->>'owner_site' FROM identities WHERE id = '$N';" 2>&1 | tail -1)" zagros_b
check "empty search_path at a non-owner: traits" "$(try "SET search_path = ''; UPDATE public.identities SET traits = '{\"name\":\"s\"}' WHERE id = '$X';")" "refused: zagros_a: a change of traits"
check "empty search_path at a non-owner: a credential type removed" \
  "$(try "SET search_path = ''; BEGIN; DELETE FROM public.identity_credentials WHERE identity_id = '$X' AND identity_credential_type_id = 2; COMMIT;")" "refused: zagros_a: removing a credential"

echo "== the hub's name comes from goat_hub_site only"
sethub zagros_a
check "the setting goat.hub_site is not read" "$(q "SET goat.hub_site = 'zagros_b'; SELECT goat_is_hub_node('zagros_b');")" f
# A login that may insert identities, at zagros_b (not the hub): a local grant
# of PLATFORM-ADMIN stays refused however its session names goat.hub_site.
q "DO \$\$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'unit_login') THEN CREATE ROLE unit_login LOGIN; END IF; END \$\$;
   GRANT USAGE ON SCHEMA public TO unit_login;
   GRANT SELECT, INSERT, UPDATE, DELETE ON identities, identity_credentials TO unit_login;" >/dev/null
node zagros_b_kratos
as_login() { # as_login <extra docker exec args...> -- <sql>   -> allowed | refused
  local args=() sql
  while [[ "$1" != -- ]]; do args+=("$1"); shift; done; shift; sql="$1"
  if docker exec -i ${args[@]+"${args[@]}"} "$C" psql -U unit_login -d kratos -v ON_ERROR_STOP=1 -tAXq -c "$sql" >/dev/null 2>&1; then
    echo allowed; else echo refused; fi
}
check "unit_login signs in" "$(as_login -- "SELECT 1;")" allowed
PAGRANT="INSERT INTO identities (metadata_public) VALUES ('{\"groups\":[\"PLATFORM-ADMIN\"]}');"
check "unit_login at zagros_b: a local PLATFORM-ADMIN grant" "$(as_login -- "$PAGRANT")" refused
check "  with SET goat.hub_site to this site" "$(as_login -- "SET goat.hub_site = 'zagros_b'; $PAGRANT")" refused
check "  with PGOPTIONS -c goat.hub_site=zagros_b" "$(as_login -e PGOPTIONS=-cgoat.hub_site=zagros_b -- "$PAGRANT")" refused
q "ALTER ROLE unit_login SET goat.hub_site = 'zagros_b';" >/dev/null
check "  with ALTER ROLE unit_login SET goat.hub_site" "$(as_login -- "$PAGRANT")" refused
q "ALTER ROLE unit_login RESET goat.hub_site; ALTER DATABASE kratos SET goat.hub_site = 'zagros_b';" >/dev/null
check "  with ALTER DATABASE kratos SET goat.hub_site" "$(as_login -- "$PAGRANT")" refused
q "ALTER DATABASE kratos RESET goat.hub_site;" >/dev/null
sethub zagros_b
check "unit_login at zagros_b, goat_hub_site names zagros_b: the grant" "$(as_login -- "$PAGRANT")" allowed
sethub zagros_a
check "a role other than the installer cannot write goat_hub_site" \
  "$(q "SET ROLE unit_app; INSERT INTO goat_hub_site (name) VALUES ('zagros_b');" >/dev/null 2>&1 && echo written || echo refused)" refused

echo "== a replicated row from a node that is not the owner (H3; the apply, sender not the owner)"
q "SELECT pg_replication_origin_create('unit_origin') WHERE NOT EXISTS (SELECT 1 FROM pg_replication_origin WHERE roname = 'unit_origin');" >/dev/null
rep() { # rep <sql>   run as Spock's apply does: replica role, a replication origin set up
  q "SET session_replication_role = replica; SELECT pg_replication_origin_session_setup('unit_origin'); $1" >/dev/null
}
node zagros_b_kratos
mk "$X" zagros_b
rep "UPDATE identities SET traits = '{\"name\":\"stale\"}', metadata_admin = '{\"owner_site\":\"zagros_a\"}',
       metadata_public = '{\"groups\":[\"g1\"],\"k\":9}', state = 'inactive' WHERE id = '$X';"
check "traits, metadata_admin and non-group metadata_public kept; groups and state taken" \
  "$(q "SELECT traits->>'name', metadata_admin->>'owner_site', metadata_public->>'k', metadata_public->'groups', state FROM identities WHERE id = '$X';" | tr '|' ' ')" \
  'n zagros_b 1 ["g1"] inactive'
mk "$X" zagros_b
rep "DELETE FROM identity_credentials WHERE identity_id = '$X';
     INSERT INTO identity_credentials (id, identity_id, identity_credential_type_id) VALUES
       ('33333333-3333-4333-8333-333333333331', '$X', 1), ('33333333-3333-4333-8333-333333333333', '$X', 3);
     INSERT INTO identity_credential_identifiers (identity_credential_id, identifier) VALUES
       ('33333333-3333-4333-8333-333333333331', 'p'), ('33333333-3333-4333-8333-333333333333', 't');"
check "a type it held is saved again; a type it lacks is dropped, with its identifier" \
  "$(q "SELECT string_agg(c.identity_credential_type_id::text || ':' || coalesce(ci.identifier, '-'), ',' ORDER BY c.identity_credential_type_id)
          FROM identity_credentials c LEFT JOIN identity_credential_identifiers ci ON ci.identity_credential_id = c.id
         WHERE c.identity_id = '$X';")" "1:p"
check "a dropped credential's identifier is not left behind" \
  "$(q "SELECT count(*) FROM identity_credential_identifiers WHERE identifier = 't';")" 0

echo "== owner_epoch: moved only by goat_transfer_owner"
node zagros_b_kratos
mk "$X" zagros_b
check "a transfer stamps owner_epoch 1" \
  "$(try "SELECT goat_transfer_owner('$X', 'zagros_b');") $(q "SELECT metadata_admin->>'owner_epoch' FROM identities WHERE id = '$X';")" "allowed 1"
check "a second transfer stamps owner_epoch 2" \
  "$(try "SELECT goat_transfer_owner('$X', 'zagros_b');") $(q "SELECT metadata_admin->>'owner_epoch' FROM identities WHERE id = '$X';")" "allowed 2"
check "owner: an update dropping owner_epoch keeps it" \
  "$(try "UPDATE identities SET metadata_admin = '{\"owner_site\":\"zagros_b\"}' WHERE id = '$X';") $(q "SELECT metadata_admin->>'owner_epoch' FROM identities WHERE id = '$X';")" "allowed 2"
check "owner: an update changing owner_epoch is refused" \
  "$(try "UPDATE identities SET metadata_admin = '{\"owner_site\":\"zagros_b\",\"owner_epoch\":7}' WHERE id = '$X';") $(q "SELECT metadata_admin->>'owner_epoch' FROM identities WHERE id = '$X';")" "refused: zagros_b: changing owner_epoch 2"

echo "== goat_transfer_owner is the only way to move owner_site or owner_epoch"
node zagros_b_kratos
mk "$X" zagros_b
q "DO \$\$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'unit_login') THEN CREATE ROLE unit_login LOGIN; END IF;
                 IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'unit_hubrole') THEN CREATE ROLE unit_hubrole LOGIN; END IF; END \$\$;
   GRANT USAGE ON SCHEMA public TO unit_login, unit_hubrole;
   GRANT SELECT, INSERT, UPDATE, DELETE ON identities, identity_credentials TO unit_login;" >/dev/null
tl() { # tl <role> <extra docker exec args...> -- <sql>   -> allowed | refused: <first error line>
  local role="$1" args=() sql err; shift
  while [[ "$1" != -- ]]; do args+=("$1"); shift; done; shift; sql="$1"
  if err=$(docker exec -i ${args[@]+"${args[@]}"} "$C" psql -U "$role" -d kratos -v ON_ERROR_STOP=1 -tAXq -c "$sql" 2>&1 >/dev/null); then
    echo allowed; else err=${err%%$'\n'*}; echo "refused: ${err#ERROR:  }"; fi
}
MOVE="UPDATE identities SET metadata_admin = '{\"owner_site\":\"zagros_c\"}' WHERE id = '$X';"
site_of() { q "SELECT metadata_admin->>'owner_site' FROM identities WHERE id = '$X';"; }
check "a login at the owner, SET goat.owner_transfer: owner_site moves" \
  "$(tl unit_login -- "SET goat.owner_transfer = '$X'; $MOVE") $(site_of)" "refused: identity $X is owned by zagros_b: moving owner_site to zagros_c is refused at zagros_b_kratos; make it at zagros_b, or from the hub by a directive (ADR 1205 D6) zagros_b"
check "  with PGOPTIONS -c goat.owner_transfer" \
  "$(tl unit_login -e "PGOPTIONS=-cgoat.owner_transfer=$X" -- "$MOVE") $(site_of)" "refused: identity $X is owned by zagros_b: moving owner_site to zagros_c is refused at zagros_b_kratos; make it at zagros_b, or from the hub by a directive (ADR 1205 D6) zagros_b"
q "ALTER ROLE unit_login SET goat.owner_transfer = '$X';" >/dev/null
check "  with ALTER ROLE unit_login SET goat.owner_transfer" \
  "$(tl unit_login -- "$MOVE") $(site_of)" "refused: identity $X is owned by zagros_b: moving owner_site to zagros_c is refused at zagros_b_kratos; make it at zagros_b, or from the hub by a directive (ADR 1205 D6) zagros_b"
q "ALTER ROLE unit_login RESET goat.owner_transfer;" >/dev/null
check "a login without EXECUTE: goat_transfer_owner" \
  "$(tl unit_login -- "SELECT goat_transfer_owner('$X', 'zagros_c');") $(site_of)" "refused: permission denied for function goat_transfer_owner zagros_b"
# The revocation guard's identities triggers read goat_revocations as the
# current user, which inside goat_transfer_owner is goat_owner_transfer: a
# stand-in table and trigger, then the file installed again as the role does.
q "CREATE TABLE IF NOT EXISTS public.goat_revocations (subject text);
   CREATE OR REPLACE FUNCTION unit_reads_revocations() RETURNS trigger LANGUAGE plpgsql AS \$f\$
   BEGIN PERFORM 1 FROM public.goat_revocations LIMIT 1; RETURN NEW; END \$f\$;
   CREATE TRIGGER unit_reads_revocations BEFORE UPDATE ON identities FOR EACH ROW EXECUTE FUNCTION unit_reads_revocations();" >/dev/null
docker exec -i "$C" psql -U postgres -d kratos -v ON_ERROR_STOP=1 -q -c "SET client_min_messages = warning;" -f - < "$GUARD"
q "GRANT EXECUTE ON FUNCTION goat_transfer_owner(uuid, text) TO unit_hubrole;" >/dev/null
check "a role granted EXECUTE: goat_transfer_owner moves it" \
  "$(tl unit_hubrole -- "SELECT goat_transfer_owner('$X', 'zagros_c');") $(site_of) $(q "SELECT metadata_admin->>'owner_epoch' FROM identities WHERE id = '$X';")" "allowed zagros_c 1"
q "REVOKE EXECUTE ON FUNCTION goat_transfer_owner(uuid, text) FROM unit_hubrole;" >/dev/null
q "DROP TRIGGER unit_reads_revocations ON identities;" >/dev/null

echo "== a replicated row is the owner's only at the latest transfer (goat_row_from_owner)"
from() { # from <sending node> <this site's metadata_admin> <the row's metadata_admin>  -> t|f
  q "SELECT goat_row_from_owner('$1', '$2', '$3');"
}
check "no transfer: the owner's row"                                  "$(from zagros_b_kratos '{"owner_site":"zagros_b"}' '{"owner_site":"zagros_b"}')" t
check "no transfer: another site's row"                               "$(from zagros_a_kratos '{"owner_site":"zagros_b"}' '{"owner_site":"zagros_b"}')" f
check "two sites, a->b: b's row from before it knew (stale target)"   "$(from zagros_b_kratos '{"owner_site":"zagros_b","owner_epoch":1}' '{"owner_site":"zagros_a"}')" f
check "two sites, a->b: b's row after the transfer"                   "$(from zagros_b_kratos '{"owner_site":"zagros_b","owner_epoch":1}' '{"owner_site":"zagros_b","owner_epoch":1}')" t
check "two sites, a->b: a's row after the transfer"                   "$(from zagros_a_kratos '{"owner_site":"zagros_b","owner_epoch":1}' '{"owner_site":"zagros_b","owner_epoch":1}')" f
check "three sites, a->c, at b: c's row from before it knew (stale target)" "$(from zagros_c_kratos '{"owner_site":"zagros_c","owner_epoch":1}' '{"owner_site":"zagros_a"}')" f
check "three sites, a->c, at b: c's row after the transfer"           "$(from zagros_c_kratos '{"owner_site":"zagros_c","owner_epoch":1}' '{"owner_site":"zagros_c","owner_epoch":1}')" t
check "three sites, a->c, at b: a's transfer row itself"              "$(from zagros_a_kratos '{"owner_site":"zagros_a"}' '{"owner_site":"zagros_c","owner_epoch":1}')" t
check "three sites, c->a after a->c, at b: c's row at epoch 1"        "$(from zagros_c_kratos '{"owner_site":"zagros_a","owner_epoch":2}' '{"owner_site":"zagros_c","owner_epoch":1}')" f

echo "== admin-issued recovery codes and links only at the owner (ADR 1205 D6)"
q "CREATE TABLE IF NOT EXISTS identity_recovery_codes (id uuid PRIMARY KEY DEFAULT gen_random_uuid(), identity_id uuid NOT NULL, code_type integer NOT NULL);
   CREATE TABLE IF NOT EXISTS identity_recovery_tokens (id uuid PRIMARY KEY DEFAULT gen_random_uuid(), identity_id uuid, token_type integer NOT NULL);" >/dev/null
docker exec -i "$C" psql -U postgres -d kratos -v ON_ERROR_STOP=1 -q \
  -c "SET client_min_messages = warning;" -f - < "$GUARD"
node zagros_b_kratos
mk "$X" zagros_a
check "non-owner: an admin recovery code"        "$(try "INSERT INTO identity_recovery_codes (identity_id, code_type) VALUES ('$X', 1);")" "refused: zagros_a: an admin-issued recovery code"
check "non-owner: an admin recovery link token"  "$(try "INSERT INTO identity_recovery_tokens (identity_id, token_type) VALUES ('$X', 1);")" "refused: zagros_a: an admin-issued recovery link"
check "non-owner: a self-service recovery code"  "$(try "INSERT INTO identity_recovery_codes (identity_id, code_type) VALUES ('$X', 2);")" allowed
check "non-owner: a self-service recovery token" "$(try "INSERT INTO identity_recovery_tokens (identity_id, token_type) VALUES ('$X', 2);")" allowed
mk "$X" zagros_b
check "owner: an admin recovery code"            "$(try "INSERT INTO identity_recovery_codes (identity_id, code_type) VALUES ('$X', 1);")" allowed
check "owner: an admin recovery link token"      "$(try "INSERT INTO identity_recovery_tokens (identity_id, token_type) VALUES ('$X', 1);")" allowed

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
  qd copytest "DELETE FROM goat_hub_site; INSERT INTO goat_hub_site (name) VALUES ('$1');" >/dev/null
  if ! id="$(qd copytest "SET application_name = '$2'; $setup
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
# taken for the copy, and the guard strips and logs its grant. It may write
# the log, so the case tells a strip from a refused write.
qd copytest "CREATE ROLE copy_login LOGIN; GRANT SELECT, INSERT ON identities TO copy_login;
             GRANT SELECT, INSERT, UPDATE ON goat_ceiling_refused TO copy_login;
             GRANT EXECUTE ON FUNCTION pg_replication_origin_session_setup(text) TO copy_login;"
marker sub_a_to_b copy_login
check "copy_login connects and sets up the origin session" \
  "$(docker exec -i "$C" psql -U copy_login -d copytest -tAXq -c "SELECT pg_replication_origin_session_setup('unit_copy'); SELECT session_user;" 2>&1 | tail -n1)" copy_login
qd copytest "DELETE FROM goat_hub_site; INSERT INTO goat_hub_site (name) VALUES ('zagros_a');" >/dev/null
logged() { qd copytest "SELECT count(*) FROM goat_ceiling_refused WHERE origin = 'unknown' AND reason = 'not_hub';"; }
before="$(logged)"
nsu="$(docker exec -i "$C" psql -U copy_login -d copytest -tAXq -c "SET application_name = 'sub_a_to_b_copy';
       SELECT pg_replication_origin_session_setup('unit_copy');
       INSERT INTO identities (metadata_public) VALUES ('{\"groups\":[\"PLATFORM-ADMIN\"]}') RETURNING id;" 2>/dev/null | grep -E '^[0-9a-f-]{36}$' || true)"
if [[ -z "$nsu" ]]; then
  nsu=refused
elif [[ "$(qd copytest "SELECT metadata_public -> 'groups' ? 'PLATFORM-ADMIN' FROM identities WHERE id = '$nsu';")" == t ]]; then
  nsu=kept
else
  nsu=stripped
fi
check "a session that is not a superuser, the marker naming its role" "$nsu" stripped
check "  its stripped grant is logged, origin unknown" "$(( $(logged) - before ))" 1

if (( fails > 0 )); then
  echo "== $fails case(s) failed"
  exit 1
fi
echo "== all cases passed"
