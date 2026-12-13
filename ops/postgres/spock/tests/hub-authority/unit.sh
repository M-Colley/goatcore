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
docker exec -i "$C" psql -U postgres -d kratos -v ON_ERROR_STOP=1 -q -1 \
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
docker exec -i "$C" psql -U postgres -d kratos -v ON_ERROR_STOP=1 -q -1 \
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

echo "== created_site: the site that created the identity, never changed (phoenix-provenance.md §2)"
cs() { q "SELECT coalesce(metadata_admin->>'created_site', 'none') || ' ' || coalesce(metadata_admin->>'owner_site', 'none') FROM identities WHERE id = '$1';"; }
reissue() { # reissue <id>   goat_identity_reissue's delete and re-insert of the identities row, under replica role
  q "BEGIN; SET LOCAL session_replication_role = replica;
     CREATE TEMP TABLE r_i ON COMMIT DROP AS SELECT * FROM identities WHERE id = '$1';
     DELETE FROM identities WHERE id = '$1'; INSERT INTO identities SELECT * FROM r_i; COMMIT;" >/dev/null
}
node zagros_b_kratos
q "SET session_replication_role = replica; DELETE FROM identities WHERE id = '$N';" >/dev/null
q "INSERT INTO identities (id, traits) VALUES ('$N', '{}');"
check "a local create is stamped with this site as created_site" "$(cs "$N")" "zagros_b zagros_b"
q "SET session_replication_role = replica; DELETE FROM identities WHERE id = '$N';" >/dev/null
q "INSERT INTO identities (id, traits, metadata_admin) VALUES ('$N', '{}', '{\"created_site\":\"zagros_c\",\"k\":1}');"
check "a local create naming another created_site gets this site's" "$(cs "$N")" "zagros_b zagros_b"
check "owner: created_site changed by an update is put back" \
  "$(try "UPDATE identities SET metadata_admin = metadata_admin || '{\"created_site\":\"zagros_c\"}' WHERE id = '$N';") $(cs "$N")" "allowed zagros_b zagros_b"
check "owner: metadata_admin dropped (a PUT without it) keeps created_site" \
  "$(try "UPDATE identities SET metadata_admin = NULL WHERE id = '$N';") $(cs "$N")" "allowed zagros_b zagros_b"
check "owner: goat_transfer_owner moves owner_site, not created_site" \
  "$(try "SELECT goat_transfer_owner('$N', 'zagros_c');") $(cs "$N")" "allowed zagros_b zagros_c"
check "non-owner (the creator): created_site changed by an update is put back" \
  "$(try "UPDATE identities SET metadata_admin = metadata_admin || '{\"created_site\":\"zagros_a\"}' WHERE id = '$N';") $(cs "$N")" "allowed zagros_b zagros_c"
node zagros_c_kratos
reissue "$N"
check "owner, not the creator: a re-issue (resave, re-assert) keeps created_site" "$(cs "$N")" "zagros_b zagros_c"
check "owner, not the creator: created_site removed by an update is put back" \
  "$(try "UPDATE identities SET metadata_admin = metadata_admin - 'created_site' WHERE id = '$N';") $(cs "$N")" "allowed zagros_b zagros_c"
mk "$X" zagros_c
check "an identity created before created_site: an update adding one is stripped" \
  "$(try "UPDATE identities SET metadata_admin = '{\"owner_site\":\"zagros_c\",\"created_site\":\"zagros_c\"}' WHERE id = '$X';") $(cs "$X")" "allowed none zagros_c"
check "an identity created before created_site: a re-issue leaves none" "$(reissue "$X"; cs "$X")" "none zagros_c"
q "SELECT spock.node_drop(node_name, true) FROM spock.node;" >/dev/null
q "SET session_replication_role = replica; DELETE FROM identities WHERE id = '$N';" >/dev/null
q "INSERT INTO identities (id, traits) VALUES ('$N', '{}');"
check "no Spock node (a goatnet of one site): no created_site is written" "$(cs "$N")" "none none"
node zagros_b_kratos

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
docker exec -i "$C" psql -U postgres -d kratos -v ON_ERROR_STOP=1 -q -1 -c "SET client_min_messages = warning;" -f - < "$GUARD"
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
docker exec -i "$C" psql -U postgres -d kratos -v ON_ERROR_STOP=1 -q -1 \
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
docker exec -i "$C" psql -U postgres -d copytest -v ON_ERROR_STOP=1 -q -1 \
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

# The owner's re-assert after a partition heals (island-mode-write-inventory.md
# section 11). The site that rejected another site's row for an identity
# queues it when it is the owner, or when the row names it as owner and its
# stored owner_epoch is higher (the former owner, after a transfer the row's
# sender had not seen); within one cut the owner's credential rows stand;
# goat_owner_reassert() re-issues the identity (goat_identity_reissue); a site
# receiving the owner's re-issue drops its own rows of the identity first.
echo "== the owner's re-assert after heal: queued, re-issued, taken whole"
node zagros_b_kratos
sethub zagros_a
q "SET session_replication_role = replica; DELETE FROM identity_credential_identifiers; DELETE FROM identity_credentials;" >/dev/null
q "ALTER TABLE identity_credentials ADD COLUMN IF NOT EXISTS config json;" >/dev/null
PA=55555555-5555-4555-8555-555555555555
q "CREATE UNIQUE INDEX IF NOT EXISTS unit_identifier_unique ON identity_credential_identifiers (identifier);
   CREATE TABLE IF NOT EXISTS identity_credential_types (id integer PRIMARY KEY, name text NOT NULL);
   INSERT INTO identity_credential_types VALUES (1, 'password'), (2, 'totp'), (3, 'webauthn'), (4, 'lookup_secret') ON CONFLICT DO NOTHING;
   CREATE TABLE IF NOT EXISTS identity_verifiable_addresses (id uuid PRIMARY KEY DEFAULT gen_random_uuid(), identity_id uuid NOT NULL, value text);
   CREATE TABLE IF NOT EXISTS unit_reissues (identity_id uuid);
   CREATE OR REPLACE FUNCTION goat_identity_reissue(p uuid) RETURNS integer LANGUAGE plpgsql AS
     \$f\$ BEGIN IF p = '77777777-7777-4777-8777-777777777777' THEN RAISE EXCEPTION 'unit: re-issue fails'; END IF;
             IF p = '$PA' THEN
               SET LOCAL session_replication_role = replica;
               CREATE TEMP TABLE unit_r ON COMMIT DROP AS SELECT * FROM identities WHERE id = p;
               DELETE FROM identities WHERE id = p; INSERT INTO identities SELECT * FROM unit_r;
             END IF;
             INSERT INTO unit_reissues (identity_id) VALUES (p); RETURN 1; END \$f\$;" >/dev/null
# Again, now that identity_credential_types is here (the check at commit).
docker exec -i "$C" psql -U postgres -d kratos -v ON_ERROR_STOP=1 -q -1 -c "SET client_min_messages = warning;" -f - < "$GUARD"
due() { # due <id>  -> the identity's queue entries
  q "SELECT count(*) FROM goat_owner_reassert_due WHERE identity_id = '$1';" 2>/dev/null || echo "no queue"
}
cleardue() {
  q "DELETE FROM goat_owner_reassert_due; DELETE FROM goat_owner_reassert_tries; DELETE FROM goat_owner_reship_short;
     DELETE FROM goat_owner_txn; DELETE FROM unit_reissues;" >/dev/null 2>&1 || true
}
queue() { # queue <id> <former owner t|f> [row epoch]
  q "SELECT goat_owner_reassert_queue('$1', 'fields', ${3:-0}, $2);" >/dev/null 2>&1
}
mkat() { # mkat <id> <metadata_admin json>  an identity holding a password (L1) and a lookup secret (L4), as the apply would write it
  local p=8; [[ "$1" == 7* ]] && p=e; [[ "$1" == 5* ]] && p=f
  q "SET session_replication_role = replica;
     DELETE FROM identity_credential_identifiers WHERE identity_credential_id IN (SELECT id FROM identity_credentials WHERE identity_id = '$1')
        OR identity_credential_id NOT IN (SELECT id FROM identity_credentials);
     DELETE FROM identity_credentials WHERE identity_id = '$1'; DELETE FROM identities WHERE id = '$1';
     INSERT INTO identities (id, traits, metadata_public, metadata_admin)
       VALUES ('$1', '{\"name\":\"n\"}', '{\"groups\":[\"g1\",\"g2\"],\"k\":1}', '$2');
     INSERT INTO identity_credentials (id, identity_id, identity_credential_type_id, config) VALUES
       ('${p}8888888-8888-4888-8888-888888888881', '$1', 1, '{}'),
       ('${p}8888888-8888-4888-8888-888888888884', '$1', 4, '{\"recovery_codes\":[{\"code\":\"c1\"},{\"code\":\"c2\"},{\"code\":\"c3\",\"used_at\":\"2026-12-01T00:00:00Z\"}]}');
     INSERT INTO identity_credential_identifiers (identity_credential_id, identifier) VALUES ('${p}8888888-8888-4888-8888-888888888881', 'pw-owner-$p');" >/dev/null
}
repq() { rep "$1" 2>/dev/null || echo failed; }
types() { q "SELECT string_agg(identity_credential_type_id::text || ':' || left(id::text, 1), ',' ORDER BY identity_credential_type_id, id) FROM identity_credentials WHERE identity_id = '$1';"; }

echo "== owner_epoch reads as a whole number of 0 or more"
check "owner_epoch -1, 2.7 and 1e30" \
  "$(q "SELECT goat_owner_epoch('{\"owner_epoch\":-1}') || ' ' || goat_owner_epoch('{\"owner_epoch\":2.7}') || ' ' || goat_owner_epoch('{\"owner_epoch\":1e30}');" 2>&1)" "0 2 0"

echo "== the re-assert's local state: one owner role, written through its functions only"
q "DO \$d\$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'unit_login') THEN CREATE ROLE unit_login NOLOGIN; END IF; END \$d\$;
   GRANT USAGE ON SCHEMA public TO unit_login;" >/dev/null
check "each table belongs to postgres" \
  "$(q "SELECT string_agg(tablename || '=' || tableowner, ',' ORDER BY tablename) FROM pg_tables
         WHERE tablename IN ('goat_owner_txn', 'goat_owner_reassert_due', 'goat_owner_reassert_tries', 'goat_owner_reship_short');" 2>&1)" \
  "goat_owner_reassert_due=postgres,goat_owner_reassert_tries=postgres,goat_owner_reship_short=postgres,goat_owner_txn=postgres"
# ory-narrow-repset refuses a database holding anything owned by a role that is
# not a superuser; its own query, read from the task, finds nothing here.
OWNED_SQL="$(python3 -c 'import sys, yaml
for t in yaml.safe_load(open(sys.argv[1])):
    if t.get("name") == "ory-narrow-repset | nothing in each database is owned by a login":
        print(t["ansible.builtin.command"]["argv"][-1])' "$(dirname "$0")/../../../../ansible/roles/ory-narrow-repset/tasks/database_ownership.yml")"
check "ory-narrow-repset's ownership check finds nothing in kratos" "$(q "$OWNED_SQL" 2>&1)" ""
for t in goat_owner_txn goat_owner_reassert_due goat_owner_reassert_tries goat_owner_reship_short; do
  check "another role: no INSERT, UPDATE or DELETE on $t" \
    "$(q "SELECT has_table_privilege('unit_login', 'public.$t', 'INSERT') OR has_table_privilege('unit_login', 'public.$t', 'UPDATE')
              OR has_table_privilege('unit_login', 'public.$t', 'DELETE');" 2>&1)" f
done
check "another role's INSERT is refused" \
  "$(q "SET ROLE unit_login; INSERT INTO goat_owner_txn (xact, kind, ref) VALUES (pg_current_xact_id(), 'held', 'x');" 2>&1 | grep -c 'permission denied')" 1
for f in "goat_owner_txn_note(text,text,jsonb)" "goat_owner_txn_mark_reissue(uuid)" "goat_owner_reassert_queue(uuid,text,bigint,boolean)" \
         "goat_owner_due_end(uuid,text)" "goat_owner_reship_short_note(uuid,text,text,text)" "goat_owner_txn_forget_aside(uuid)" \
         "goat_owner_txn_get(text,text)" "goat_owner_reassert(uuid)"; do
  check "another role: no EXECUTE on $f" "$(q "SELECT has_function_privilege('unit_login', '$f', 'EXECUTE');" 2>&1)" f
done
check "another role's call of a writer is refused" \
  "$(q "SET ROLE unit_login; SELECT goat_owner_txn_note('held', 'x', NULL);" 2>&1 | grep -c 'permission denied')" 1
check "a queue row's owner_epoch is 0 or more" \
  "$(q "INSERT INTO goat_owner_reassert_due (identity_id, reason, row_epoch) VALUES ('$X', 'fields', -1);" 2>&1 | grep -c 'check constraint')" 1
check "a row tagged with another transaction's id is refused" \
  "$(q "INSERT INTO goat_owner_txn (xact, kind, ref) VALUES ((pg_current_xact_id()::text::bigint + 1)::text::xid8, 'held', 'x');" 2>&1 | grep -c 'its own transaction')" 1
check "a transaction's rows are cleared at its commit" \
  "$(q "SELECT goat_owner_txn_note('held', 'x', NULL);" >/dev/null 2>&1; q "SELECT count(*) FROM goat_owner_txn;" 2>&1)" 0

cleardue; mkat "$X" '{"owner_site":"zagros_b"}'
repq "UPDATE identities SET traits = '{\"name\":\"stale\"}' WHERE id = '$X';"
check "owner: another site's row with other traits is queued"          "$(due "$X")" 1
cleardue; mkat "$X" '{"owner_site":"zagros_b"}'
repq "UPDATE identities SET metadata_public = '{\"groups\":[\"g1\"],\"k\":1}' WHERE id = '$X';"
check "owner: another site's row that differs only in groups is not"    "$(due "$X")" 0
cleardue; mkat "$X" '{"owner_site":"zagros_a"}'
repq "UPDATE identities SET traits = '{\"name\":\"stale\"}' WHERE id = '$X';"
check "neither the owner nor the former owner: not queued"              "$(due "$X")" 0
cleardue; mkat "$X" '{"owner_site":"zagros_c","owner_epoch":1}'
repq "UPDATE identities SET metadata_admin = '{\"owner_site\":\"zagros_b\"}' WHERE id = '$X';"
check "the former owner (the row names this site, at a lower epoch): queued" "$(due "$X") $(q "SELECT former_owner FROM goat_owner_reassert_due WHERE identity_id = '$X';" 2>&1)" "1 t"
cleardue; mkat "$X" '{"owner_site":"zagros_c","owner_epoch":1}'
repq "UPDATE identities SET traits = '{\"name\":\"stale\"}', metadata_admin = '{\"owner_site\":\"zagros_a\"}' WHERE id = '$X';"
check "three sites: a lower-epoch row naming another site is not queued here" "$(due "$X")" 0

# Within one cut the owner's credential rows stand. The non-owner's save
# deletes the ids it held (here 99..., which the owner replaced with 88...)
# and inserts its own; no clock is compared.
CROSS="DELETE FROM identity_credentials WHERE id IN ('99999999-9999-4999-8999-999999999991', '99999999-9999-4999-8999-999999999994');
       INSERT INTO identity_credentials (id, identity_id, identity_credential_type_id, config) VALUES
         ('aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa1', '$X', 1, '{}'),
         ('aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa4', '$X', 4, '{\"recovery_codes\":[{\"code\":\"c1\"},{\"code\":\"c2\",\"used_at\":\"2026-12-02T00:00:00Z\"},{\"code\":\"c3\"}]}');
       INSERT INTO identity_credential_identifiers (identity_credential_id, identifier) VALUES ('aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa1', 'pw-other');"
cleardue; mkat "$X" '{"owner_site":"zagros_b"}'
repq "$CROSS"
check "owner, a crossing save: the owner's password and lookup rows stand" "$(types "$X")" "1:8,4:8"
check "  the other site's identifier is not left behind"                 "$(q "SELECT count(*) FROM identity_credential_identifiers WHERE identifier = 'pw-other';")" 0
check "  a code used at either site stays used (c2 there, c3 here)"      \
  "$(q "SELECT string_agg(e->>'code' || '=' || CASE WHEN e ? 'used_at' THEN 'used' ELSE 'free' END, ',')
          FROM identity_credentials c, jsonb_array_elements(c.config::jsonb -> 'recovery_codes') e WHERE c.id = '88888888-8888-4888-8888-888888888884';")" \
  "c1=free,c2=used,c3=used"
check "  and the identity is queued"                                     "$(due "$X")" 1
cleardue; mkat "$X" '{"owner_site":"zagros_b"}'
q "SET session_replication_role = replica; DELETE FROM identity_credentials WHERE id = '88888888-8888-4888-8888-888888888884';" >/dev/null
repq "DELETE FROM identity_credentials WHERE id = '88888888-8888-4888-8888-888888888881';
      INSERT INTO identity_credentials (id, identity_id, identity_credential_type_id, config) VALUES
        ('aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa1', '$X', 1, '{}'), ('aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa4', '$X', 4, '{}');"
check "owner reset a type, then another site's later save: the reset holds; that save's password is taken" "$(types "$X")" "1:a"
check "  and the identity is queued"                                     "$(due "$X")" 1
OWNPW="DELETE FROM identity_credentials WHERE id = '88888888-8888-4888-8888-888888888881';
       INSERT INTO identity_credentials (id, identity_id, identity_credential_type_id, config) VALUES ('aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa1', '$X', 1, '{}');
       INSERT INTO identity_credential_identifiers (identity_credential_id, identifier) VALUES ('aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa1', 'pw-own');"
cleardue; mkat "$X" '{"owner_site":"zagros_b"}'
repq "$OWNPW"
check "no crossing: the person's own password change at another site is taken" "$(types "$X")" "1:a,4:8"
check "  and nothing is queued"                                          "$(due "$X")" 0
cleardue; mkat "$X" '{"owner_site":"zagros_b"}'
q "SELECT goat_owner_reassert_queue('$X', 'fields', 0, false); SELECT goat_owner_reassert('$X');" >/dev/null 2>&1
repq "$OWNPW"
check "another site's save of an identity this site re-issued in the last hour: taken, and queued again" "$(types "$X") $(due "$X")" "1:a,4:8 1"
cleardue; mkat "$X" '{"owner_site":"zagros_b"}'
q "SELECT goat_owner_reassert_queue('$X', 'fields', 0, false); SELECT goat_owner_reassert('$X');" >/dev/null 2>&1
repq "UPDATE identities SET metadata_public = '{\"groups\":[\"g1\",\"g2\",\"g3\"],\"k\":1}' WHERE id = '$X';"
check "another site's save of the identity row alone, after a re-issue here in the last hour: queued again" "$(due "$X")" 1
cleardue; mkat "$X" '{"owner_site":"zagros_a"}'
repq "$CROSS"
check "a site that is neither owner nor former owner queues nothing"     "$(due "$X")" 0

# What a transaction notes is read by that transaction only.
NEWTYPE="INSERT INTO identity_credentials (id, identity_id, identity_credential_type_id, config) VALUES ('aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa2', '$X', 2, '{}');
         INSERT INTO identity_credential_identifiers (identity_credential_id, identifier) VALUES ('aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa2', 'new-type');"
newtype_in() { echo "$(types "$X") $(q "SELECT count(*) FROM identity_credential_identifiers WHERE identifier = 'new-type';")"; }
cleardue; mkat "$X" '{"owner_site":"zagros_b"}'
q "ALTER TABLE goat_owner_txn DISABLE TRIGGER goat_owner_txn_tag;" >/dev/null
q "INSERT INTO goat_owner_txn (xact, kind, ref)
     SELECT (pg_current_xact_id()::text::bigint + g)::text::xid8, 'held', '$X:2' FROM generate_series(1, 50) g;" >/dev/null
q "ALTER TABLE goat_owner_txn ENABLE ALWAYS TRIGGER goat_owner_txn_tag;" >/dev/null
for _ in 1 2 3; do repq "$NEWTYPE"; done
check "rows written ahead for the next transactions' ids: another site's new type is dropped" "$(newtype_in)" "1:8,4:8 0"
q "DELETE FROM goat_owner_txn;" >/dev/null
for how in database role session; do
  cleardue; mkat "$X" '{"owner_site":"zagros_b"}'
  case "$how" in
    database) q "ALTER DATABASE kratos SET goat.creds_held = ' $X:2';" >/dev/null; repq "$NEWTYPE"; q "ALTER DATABASE kratos RESET goat.creds_held;" >/dev/null ;;
    role)     q "ALTER ROLE postgres SET goat.creds_held = ' $X:2';" >/dev/null; repq "$NEWTYPE"; q "ALTER ROLE postgres RESET goat.creds_held;" >/dev/null ;;
    session)  repq "SET goat.creds_held = ' $X:2'; $NEWTYPE" ;;
  esac
  check "a value preset for the $how does not change what a replicated transaction holds" "$(newtype_in)" "1:8,4:8 0"
  cleardue; mkat "$X" '{"owner_site":"zagros_b"}'
  case "$how" in
    database) q "ALTER DATABASE kratos SET goat.creds_dropped = ' aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa1';" >/dev/null; repq "$OWNPW"; q "ALTER DATABASE kratos RESET goat.creds_dropped;" >/dev/null ;;
    role)     q "ALTER ROLE postgres SET goat.creds_dropped = ' aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa1';" >/dev/null; repq "$OWNPW"; q "ALTER ROLE postgres RESET goat.creds_dropped;" >/dev/null ;;
    session)  repq "SET goat.creds_dropped = ' aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa1'; $OWNPW" ;;
  esac
  check "  nor which identifiers it keeps ($how)" "$(q "SELECT count(*) FROM identity_credential_identifiers WHERE identifier = 'pw-own';")" 1
done

echo "== goat_owner_reassert: the queue entry's life"
cleardue; mkat "$X" '{"owner_site":"zagros_b"}'
check "nothing queued: nothing to do"                                   "$(q "SELECT goat_owner_reassert('$X');" 2>&1)" nothing
queue "$X" false
check "owner: re-issued"                                                "$(q "SELECT goat_owner_reassert('$X');" 2>&1)" resaved
check "  once, and its entry removed in the same transaction"           "$(q "SELECT count(*) FROM unit_reissues; SELECT count(*) FROM goat_owner_reassert_due;" 2>&1 | tr '\n' ' ')" "1 0 "
check "  a re-run does nothing"                                         "$(q "SELECT goat_owner_reassert('$X');" 2>&1) $(q "SELECT count(*) FROM unit_reissues;")" "nothing 1"
cleardue; mkat "$X" '{"owner_site":"zagros_a"}'
queue "$X" false
check "neither owner nor former owner: not re-issued, entry removed"    "$(q "SELECT goat_owner_reassert('$X');" 2>&1) $(due "$X") $(q "SELECT count(*) FROM unit_reissues;")" "not_owner 0 0"
cleardue; mkat "$X" '{"owner_site":"zagros_c","owner_epoch":1}'
queue "$X" true
check "the former owner, at a higher stored epoch than the row: re-issued" "$(q "SELECT goat_owner_reassert('$X');" 2>&1)" resaved
cleardue; mkat "$X" '{"owner_site":"zagros_c","owner_epoch":1}'
queue "$X" false
check "a higher stored epoch, but the row did not name this site: not re-issued" "$(q "SELECT goat_owner_reassert('$X');" 2>&1)" not_owner
cleardue; mkat "$X" '{"owner_site":"zagros_c"}'
check "a non-owner's local write of owner_epoch is refused"             "$(try "UPDATE identities SET metadata_admin = '{\"owner_site\":\"zagros_c\",\"owner_epoch\":5}' WHERE id = '$X';")" "refused: zagros_c: a change of metadata_admin"
queue "$X" true
check "  so it cannot claim the former-owner case"                      "$(q "SELECT goat_owner_reassert('$X');" 2>&1)" not_owner
F=77777777-7777-4777-8777-777777777777
cleardue; mkat "$F" '{"owner_site":"zagros_b"}'
queue "$F" false
check "a failed re-issue keeps the entry and counts the attempt"        "$(q "SELECT goat_owner_reassert('$F');" 2>&1) $(q "SELECT attempts FROM goat_owner_reassert_due WHERE identity_id = '$F';" 2>&1)" "failed 1"
q "SELECT goat_owner_reassert('$F'); SELECT goat_owner_reassert('$F');" >/dev/null 2>&1
check "  a fourth attempt within the hour, failures counted, is capped" "$(q "SELECT goat_owner_reassert('$F');" 2>&1)" capped
check "  counted: pending, capped, failing" "$(q "SELECT pending || ' ' || capped || ' ' || failing FROM goat_owner_reassert_counts();" 2>&1)" "1 1 1"
q "SET session_replication_role = replica; DELETE FROM identities WHERE id = '$F';" >/dev/null
cleardue; mkat "$X" '{"owner_site":"zagros_b"}'
for _ in 1 2 3; do q "SELECT goat_owner_reassert_queue('$X', 'fields', 0, false); SELECT goat_owner_reassert('$X');" >/dev/null 2>&1; done
queue "$X" false
check "a fourth re-issue of one identity within the hour is capped"     "$(q "SELECT goat_owner_reassert('$X');" 2>&1) $(q "SELECT count(*) FROM unit_reissues;") $(q "SELECT capped FROM goat_owner_reassert_counts();" 2>&1)" "capped 3 1"
check "goat_owner_reassert: no EXECUTE for PUBLIC" \
  "$(q "SELECT has_function_privilege('public', 'goat_owner_reassert(uuid)', 'EXECUTE');" 2>&1)" f
# A platform admin owned by a site that is not the hub: its owner's re-issue
# of the stored row is not a new grant.
cleardue; mkat "$PA" '{"owner_site":"zagros_b"}'
sethub zagros_b
q "SET session_replication_role = replica; UPDATE identities SET metadata_public = '{\"groups\":[\"PLATFORM-ADMIN\"]}' WHERE id = '$PA';" >/dev/null
sethub zagros_a
queue "$PA" false
check "the owner re-issues a platform admin it holds (the hub is another site)" "$(q "SELECT goat_owner_reassert('$PA');" 2>&1)" resaved
check "  and the group stays" "$(q "SELECT metadata_public->'groups' FROM identities WHERE id = '$PA';")" '["PLATFORM-ADMIN"]'
check "a delete and insert granting it here without a re-issue is still refused" \
  "$(q "SET session_replication_role = replica; DELETE FROM identities WHERE id = '$PA';
        INSERT INTO identities (id, traits, metadata_public, metadata_admin) VALUES ('$PA', '{}', '{\"groups\":[\"PLATFORM-ADMIN\"]}', '{\"owner_site\":\"zagros_b\"}');" 2>&1 | grep -c 'only the hub')" 1
q "SET session_replication_role = replica; DELETE FROM identities WHERE id = '$PA';" >/dev/null
cleardue

# The runner's re-issue step (spock-hub-directives.sh), against this
# container: it logs the identity id, reason, result and attempt only.
echo "== spock-hub-directives re-issues the queue and logs no row"
docker exec "$C" psql -U postgres -v ON_ERROR_STOP=1 -q -c "CREATE DATABASE netbird;" >/dev/null 2>&1 || true
docker exec -i "$C" psql -U postgres -d netbird -v ON_ERROR_STOP=1 -q -c "CREATE OR REPLACE VIEW goat_hub_directives_pending AS
  SELECT ''::text AS id, ''::text AS kind, ''::text AS subject, '{}'::jsonb AS body, ''::text AS origin WHERE false;
  CREATE TABLE IF NOT EXISTS goat_hub_directive_applied (id text, verdict text);" >/dev/null
RUNENV="${TMPDIR:-/tmp}/hub-authority-unit-$$.env"
PROM="${TMPDIR:-/tmp}/hub-authority-unit-$$.prom"
runner() { # runner <true|false>  -> the runner's output
  printf '%s\n' "HUB_DIRECTIVES_SITE=zagros_b" "HUB_DIRECTIVES_HUB=zagros_a" "HUB_DIRECTIVES_DBS=kratos" \
    "HUB_DIRECTIVES_KRATOS=http://127.0.0.1:9" "HUB_DIRECTIVES_TEXTFILE=$PROM" "HUB_DIRECTIVES_POSTGRES=$C" \
    "HUB_DIRECTIVES_OWNER_REASSERT=$1" > "$RUNENV"
  HUB_DIRECTIVES_ENV_FILE="$RUNENV" bash "$REPO/ops/ansible/roles/spock-hub-directives/files/spock-hub-directives.sh" 2>&1
}
cleardue; node zagros_b_kratos; mkat "$X" '{"owner_site":"zagros_b","note":"PLANTED-ADMIN-NOTE"}'
q "UPDATE identity_credentials SET config = '{\"hashed_password\":\"\$2a\$12\$PLANTEDHASHPLANTEDHASH\"}' WHERE identity_id = '$X' AND identity_credential_type_id = 1;
   SELECT goat_owner_reassert_queue('$X', 'credentials', 0, false);" >/dev/null 2>&1
check "flag off: nothing re-issued"                                     "$(runner false | grep -c reassert) $(due "$X")" "0 1"
check "  the pending count is exported all the same"                    "$(grep -c '^goat_owner_reassert_pending{site="zagros_b"} 1$' "$PROM")" 1
out=$(runner true)
check "flag on: the queued identity is re-issued and logged"            "$(grep -c "reassert $X credentials resaved attempt 1" <<<"$out") $(due "$X")" "1 0"
check "  the log carries no credential or admin field"                  "$(grep -c "PLANTED" <<<"$out")" 0
check "  a re-run re-issues nothing"                                    "$(runner true | grep -c "reassert ") $(q "SELECT count(*) FROM unit_reissues;")" "0 1"
check "  failing and short counts are exported"                         "$(grep -c '^goat_owner_reassert_failing\|^goat_owner_reship_short' "$PROM")" 2
check "  and the counts query's success"                                "$(grep -c '^goat_owner_reassert_counts_ok{site="zagros_b"} 1$' "$PROM")" 1
cp "$PROM" "$PROM.before"
docker exec "$C" psql -U postgres -d netbird -q -c "ALTER TABLE goat_hub_directive_applied RENAME TO goat_hub_directive_applied_away;" >/dev/null
rc=0; runner false >/dev/null || rc=$?
docker exec "$C" psql -U postgres -d netbird -q -c "ALTER TABLE goat_hub_directive_applied_away RENAME TO goat_hub_directive_applied;" >/dev/null
check "a count the run cannot read: the run fails and leaves the last file" "$([ "$rc" -ne 0 ] && echo failed || echo ok) $(cmp -s "$PROM" "$PROM.before" && echo same || echo changed)" "failed same"
rm -f "$PROM.before"
q "ALTER FUNCTION goat_owner_reassert_counts() RENAME TO goat_owner_reassert_counts_away;" >/dev/null
runner false >/dev/null
check "a counts query that fails is exported as such, not as no series" "$(grep -c '^goat_owner_reassert_counts_ok{site="zagros_b"} 0$' "$PROM")" 1
q "ALTER FUNCTION goat_owner_reassert_counts_away() RENAME TO goat_owner_reassert_counts;" >/dev/null
rm -f "$RUNENV" "$PROM"; cleardue
q "SET session_replication_role = replica; DELETE FROM identities WHERE id = '$X';" >/dev/null

# The owner's re-issue, as a receiver sees it. The sending node is named
# through the re-seed copy path the guard already has (a client backend with
# an origin session, application_name <sub>_copy, a goat_reseed_copy row):
# here the provider zagros_a_kratos.
echo "== a site receiving the owner's re-issue takes it whole"
docker exec "$C" psql -U postgres -v ON_ERROR_STOP=1 -q -c "CREATE DATABASE unitsrc;" >/dev/null 2>&1 || true
docker exec -i "$C" psql -U postgres -d unitsrc -v ON_ERROR_STOP=1 -tAXq -c "CREATE EXTENSION IF NOT EXISTS spock;
  SELECT spock.node_create('zagros_a_kratos', 'host=/var/run/postgresql dbname=unitsrc user=postgres')
   WHERE NOT EXISTS (SELECT 1 FROM spock.node);" >/dev/null
q "SELECT spock.node_drop(node_name, true) FROM spock.node;
   SELECT spock.node_create('zagros_b_kratos', 'host=/var/run/postgresql dbname=kratos user=postgres');
   SELECT spock.sub_create(subscription_name := 'sub_a_to_b', provider_dsn := 'host=/var/run/postgresql dbname=unitsrc user=postgres',
          replication_sets := ARRAY['default'], synchronize_data := false, synchronize_structure := false, forward_origins := ARRAY[]::text[]);
   DELETE FROM goat_reseed_copy; INSERT INTO goat_reseed_copy (sub_name, copy_user) VALUES ('sub_a_to_b', 'postgres');" >/dev/null
from_owner() { # from_owner <sql>  run with zagros_a_kratos as the sending node
  q "SET session_replication_role = replica; SET application_name = 'sub_a_to_b_copy';
     SELECT pg_replication_origin_session_setup('unit_origin'); $1" >/dev/null 2>&1 || echo failed
}
check "the sending node in these cases" \
  "$(q "SET application_name = 'sub_a_to_b_copy'; SELECT pg_replication_origin_session_setup('unit_origin'); SELECT goat_sending_node();" | tail -1)" zagros_a_kratos
reship() { # reship <metadata_admin json> [groups json] [credential sql]  the sender's re-issue of X
  echo "DELETE FROM identity_credential_identifiers WHERE identity_credential_id = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb1';
  DELETE FROM identity_credentials WHERE id = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb1';
  DELETE FROM identities WHERE id = '$X';
  INSERT INTO identities (id, traits, metadata_public, metadata_admin)
    VALUES ('$X', '{\"name\":\"owner\"}', '{\"groups\":${2:-[\"g1\"]},\"k\":1}', '$1');
  ${3-INSERT INTO identity_credentials (id, identity_id, identity_credential_type_id, config) VALUES ('bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb1', '$X', 1, '{}');
  INSERT INTO identity_credential_identifiers (identity_credential_id, identifier) VALUES ('bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb1', 'person');}"
}
local_rows() { # this site's own rows of X: a password whose identifier the owner's also uses, and a second factor
  q "SET session_replication_role = replica;
     DELETE FROM identity_credential_identifiers WHERE identity_credential_id IN (SELECT id FROM identity_credentials WHERE identity_id = '$X');
     DELETE FROM identity_credentials WHERE identity_id = '$X';
     INSERT INTO identity_credentials (id, identity_id, identity_credential_type_id, config) VALUES
       ('cccccccc-cccc-4ccc-8ccc-ccccccccccc1', '$X', 1, '{}'), ('cccccccc-cccc-4ccc-8ccc-ccccccccccc2', '$X', 2, '{}');
     INSERT INTO identity_credential_identifiers (identity_credential_id, identifier) VALUES
       ('cccccccc-cccc-4ccc-8ccc-ccccccccccc1', 'person'), ('cccccccc-cccc-4ccc-8ccc-ccccccccccc2', 'second');" >/dev/null
}
creds() { q "SELECT string_agg(c.identity_credential_type_id::text || ':' || left(c.id::text, 1) || ':' || coalesce(ci.identifier, '-'), ',' ORDER BY c.id)
               FROM identity_credentials c LEFT JOIN identity_credential_identifiers ci ON ci.identity_credential_id = c.id
              WHERE c.identity_id = '$X';"; }
shortrec() { q "SELECT coalesce(string_agg(cred_type || ':' || reason, ',' ORDER BY cred_type), '-') FROM goat_owner_reship_short WHERE identity_id = '$X';" 2>&1; }
cleardue; mkat "$X" '{"owner_site":"zagros_a"}'; local_rows
check "the owner's re-issue lands"                                      "$(from_owner "$(reship '{"owner_site":"zagros_a"}')")" ""
check "  this site's own rows are gone; the owner's are whole"          "$(creds)" "1:b:person"
check "  the owner's traits are taken"                                  "$(q "SELECT traits->>'name' FROM identities WHERE id = '$X';")" owner
check "  nothing is queued here, and no shortfall is recorded (a second factor the owner does not hold)" "$(due "$X") $(shortrec)" "0 -"
cleardue; mkat "$X" '{"owner_site":"zagros_c"}'; local_rows
from_owner "$(reship '{"owner_site":"zagros_c"}')" >/dev/null
check "a re-issue from a sender that is not the owner: this site's rows stay" "$(creds)" "1:c:person,2:c:second"
check "  and this site's owner-held fields stay; groups are taken" \
  "$(q "SELECT traits->>'name', metadata_admin->>'owner_site', metadata_public->>'k', metadata_public->'groups' FROM identities WHERE id = '$X';" | tr '|' ' ')" \
  'n zagros_c 1 ["g1"]'
# The delay case: this site became the owner at epoch 1 and edited the
# identity; the former owner, which had not seen the edit, re-issues its copy.
cleardue; mkat "$X" '{"owner_site":"zagros_b","owner_epoch":1}'; local_rows
from_owner "$(reship '{"owner_site":"zagros_b","owner_epoch":1}')" >/dev/null
check "a re-issue from the former owner at the owner: the owner's traits and rows stay" \
  "$(q "SELECT traits->>'name' FROM identities WHERE id = '$X';") $(creds)" "n 1:c:person,2:c:second"
check "  and the owner queues the identity" "$(due "$X")" 1
cleardue; mkat "$X" '{"owner_site":"zagros_a"}'; local_rows
from_owner "INSERT INTO identity_credentials (id, identity_id, identity_credential_type_id, config) VALUES ('dddddddd-dddd-4ddd-8ddd-ddddddddddd3', '$X', 3, '{}');" >/dev/null
check "an owner's write that does not re-issue the identity leaves this site's rows" "$(creds)" "1:c:person,2:c:second,3:d:-"
cleardue; mkat "$X" '{"owner_site":"zagros_a"}'; local_rows
q "SET session_replication_role = replica; DELETE FROM identities WHERE id = '$X';" >/dev/null
q "ALTER TABLE goat_owner_txn DISABLE TRIGGER goat_owner_txn_tag;" >/dev/null
q "INSERT INTO goat_owner_txn (xact, kind, ref, md)
     SELECT (pg_current_xact_id()::text::bigint + g)::text::xid8, 'stash', '$X',
            '{\"metadata_admin\":{\"owner_site\":\"zagros_a\"}}' FROM generate_series(0, 50) g;" >/dev/null
q "ALTER TABLE goat_owner_txn ENABLE ALWAYS TRIGGER goat_owner_txn_tag;" >/dev/null
from_owner "INSERT INTO identities (id, traits, metadata_public, metadata_admin)
              VALUES ('$X', '{\"name\":\"owner\"}', '{\"groups\":[\"g1\"],\"k\":1}', '{\"owner_site\":\"zagros_a\"}');" >/dev/null
check "a deleted row noted ahead for the next transactions' ids: the owner's later insert is not a re-issue" "$(creds)" "1:c:person,2:c:second"
q "DELETE FROM goat_owner_txn;" >/dev/null
# A change the receiver cannot apply (here an identifier another identity
# holds here) is skipped alone, as Spock's discard does; the re-issue that
# leaves the identity a credential without its identifier is recorded.
cleardue; mkat "$X" '{"owner_site":"zagros_a"}'; local_rows
q "SET session_replication_role = replica; DELETE FROM identities WHERE id = '$N';
   INSERT INTO identities (id, traits, metadata_public, metadata_admin) VALUES ('$N', '{}', '{}', '{\"owner_site\":\"zagros_a\"}');
   INSERT INTO identity_credentials (id, identity_id, identity_credential_type_id, config) VALUES ('eeeeeeee-eeee-4eee-8eee-eeeeeeeeeee1', '$N', 1, '{}');
   INSERT INTO identity_credential_identifiers (identity_credential_id, identifier) VALUES ('eeeeeeee-eeee-4eee-8eee-eeeeeeeeeee1', 'taken-here');" >/dev/null
from_owner "$(reship '{"owner_site":"zagros_a"}' '["g1"]' "INSERT INTO identity_credentials (id, identity_id, identity_credential_type_id, config) VALUES ('bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb1', '$X', 1, '{}');
  DO \$d\$ BEGIN INSERT INTO identity_credential_identifiers (identity_credential_id, identifier) VALUES ('bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb1', 'taken-here');
              EXCEPTION WHEN unique_violation THEN NULL; END \$d\$;")" >/dev/null
check "a re-issue that leaves a credential without its identifier is recorded" "$(shortrec)" "1:identifier_gone"
cleardue; mkat "$X" '{"owner_site":"zagros_a"}'; local_rows
from_owner "$(reship '{"owner_site":"zagros_a"}' '["g1"]' '')" >/dev/null
check "a re-issue that leaves no password is recorded" "$(shortrec)" "1:type_gone"
q "SET session_replication_role = replica; DELETE FROM identity_credential_identifiers WHERE identity_credential_id = 'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeee1';
   DELETE FROM identity_credentials WHERE identity_id = '$N'; DELETE FROM identities WHERE id = '$N';" >/dev/null
# A lookup code used here stays used when the owner's re-issue replaces this
# site's lookup_secret row with its own.
cleardue; mkat "$X" '{"owner_site":"zagros_a"}'; local_rows
q "SET session_replication_role = replica;
   INSERT INTO identity_credentials (id, identity_id, identity_credential_type_id, config) VALUES
     ('cccccccc-cccc-4ccc-8ccc-ccccccccccc4', '$X', 4, '{\"recovery_codes\":[{\"code\":\"c1\",\"used_at\":\"2026-12-03T00:00:00Z\"},{\"code\":\"c2\"}]}');" >/dev/null
from_owner "$(reship '{"owner_site":"zagros_a"}' '["g1"]' "INSERT INTO identity_credentials (id, identity_id, identity_credential_type_id, config) VALUES
    ('bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb1', '$X', 1, '{}'),
    ('bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb4', '$X', 4, '{\"recovery_codes\":[{\"code\":\"c1\"},{\"code\":\"c2\"}]}');
  INSERT INTO identity_credential_identifiers (identity_credential_id, identifier) VALUES ('bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb1', 'person');")" >/dev/null
check "the owner's re-issue: a lookup code used here stays used" \
  "$(q "SELECT string_agg(e->>'code' || '=' || CASE WHEN e ? 'used_at' THEN 'used' ELSE 'free' END, ',')
          FROM identity_credentials c, jsonb_array_elements(c.config::jsonb -> 'recovery_codes') e WHERE c.id = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb4';")" \
  "c1=used,c2=free"
codes() { q "SELECT string_agg(e->>'code' || '=' || CASE WHEN e ? 'used_at' THEN 'used' ELSE 'free' END, ',')
               FROM identity_credentials c, jsonb_array_elements(c.config::jsonb -> 'recovery_codes') e WHERE c.id = '$1';"; }
# The owner writes the identity again before this site's use of the code has
# reached it: its rows still carry the code unused.
from_owner "DELETE FROM identity_credential_identifiers WHERE identity_credential_id = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb1';
  DELETE FROM identity_credentials WHERE id IN ('bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb1', 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb4');
  DELETE FROM identities WHERE id = '$X';
  INSERT INTO identities (id, traits, metadata_public, metadata_admin)
    VALUES ('$X', '{\"name\":\"owner\"}', '{\"groups\":[\"g1\"],\"k\":1}', '{\"owner_site\":\"zagros_a\"}');
  INSERT INTO identity_credentials (id, identity_id, identity_credential_type_id, config) VALUES
    ('bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb1', '$X', 1, '{}'),
    ('bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb4', '$X', 4, '{\"recovery_codes\":[{\"code\":\"c1\"},{\"code\":\"c2\"}]}');
  INSERT INTO identity_credential_identifiers (identity_credential_id, identifier) VALUES ('bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb1', 'person');" >/dev/null
check "  a second re-issue from the owner: the code stays used"         "$(codes bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb4)" "c1=used,c2=free"
from_owner "DELETE FROM identity_credentials WHERE id = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb4';
  INSERT INTO identity_credentials (id, identity_id, identity_credential_type_id, config) VALUES
    ('dddddddd-dddd-4ddd-8ddd-ddddddddddd4', '$X', 4, '{\"recovery_codes\":[{\"code\":\"c1\"},{\"code\":\"c2\"}]}');
  UPDATE identities SET traits = '{\"name\":\"owner2\"}' WHERE id = '$X';" >/dev/null
check "  an ordinary save from the owner: the code stays used"          "$(codes dddddddd-dddd-4ddd-8ddd-ddddddddddd4)" "c1=used,c2=free"
# The person uses c2 here (Kratos's save writes the row with a fresh id),
# and the owner, which saw neither use, saves its row again.
q "SET session_replication_role = replica; DELETE FROM identity_credentials WHERE id = 'dddddddd-dddd-4ddd-8ddd-ddddddddddd4';
   INSERT INTO identity_credentials (id, identity_id, identity_credential_type_id, config) VALUES
     ('f4f4f4f4-f4f4-4f4f-8f4f-f4f4f4f4f4f4', '$X', 4, '{\"recovery_codes\":[{\"code\":\"c1\",\"used_at\":\"2026-12-03T00:00:00Z\"},{\"code\":\"c2\",\"used_at\":\"2026-12-04T00:00:00Z\"}]}');" >/dev/null
from_owner "DELETE FROM identity_credentials WHERE id = 'dddddddd-dddd-4ddd-8ddd-ddddddddddd4';
  INSERT INTO identity_credentials (id, identity_id, identity_credential_type_id, config) VALUES
    ('dddddddd-dddd-4ddd-8ddd-ddddddddddd4', '$X', 4, '{\"recovery_codes\":[{\"code\":\"c1\"},{\"code\":\"c2\"}]}');" >/dev/null
check "  an owner save beside a row this site wrote since: no code freed" "$(codes dddddddd-dddd-4ddd-8ddd-ddddddddddd4) $(codes f4f4f4f4-f4f4-4f4f-8f4f-f4f4f4f4f4f4)" "c1=used,c2=used c1=used,c2=used"
# A save made here (not received) from a read taken before a code was used:
# it deletes the rows and writes the code unused. A login with no right on
# the re-assert's writers makes it.
q "GRANT SELECT, INSERT, DELETE ON identity_credentials TO unit_login;" >/dev/null
check "  a save made here from an earlier read: no code freed, and the login needs no other right" \
  "$(q "SET ROLE unit_login; DELETE FROM identity_credentials WHERE identity_id = '$X' AND identity_credential_type_id = 4;
        INSERT INTO identity_credentials (id, identity_id, identity_credential_type_id, config) VALUES
          ('f5f5f5f5-f5f5-4f5f-8f5f-f5f5f5f5f5f5', '$X', 4, '{\"recovery_codes\":[{\"code\":\"c1\"},{\"code\":\"c2\"}]}');" 2>&1 | grep -c 'permission denied') $(codes f5f5f5f5-f5f5-4f5f-8f5f-f5f5f5f5f5f5)" "0 c1=used,c2=used"
q "REVOKE SELECT, INSERT, DELETE ON identity_credentials FROM unit_login;" >/dev/null
cleardue; mkat "$X" '{"owner_site":"zagros_a"}'; local_rows
q "SET session_replication_role = replica; DELETE FROM identity_verifiable_addresses WHERE identity_id = '$X';
   INSERT INTO identity_verifiable_addresses (identity_id, value) VALUES ('$X', 'person@example.org');" >/dev/null
from_owner "$(reship '{"owner_site":"zagros_a"}')" >/dev/null
check "a re-issue that leaves no verifiable address it had here is recorded" "$(shortrec)" "@identity_verifiable_addresses:address_gone"
q "SET session_replication_role = replica; DELETE FROM identity_verifiable_addresses WHERE identity_id = '$X';" >/dev/null
# The ceiling at the receiver: a re-issue of a row that held the group keeps
# it; one that adds it is still refused (the hub here is zagros_c).
sethub zagros_c
cleardue; mkat "$X" '{"owner_site":"zagros_a"}'
sethub zagros_b
q "SET session_replication_role = replica; UPDATE identities SET metadata_public = '{\"groups\":[\"PLATFORM-ADMIN\"],\"k\":1}' WHERE id = '$X';" >/dev/null
sethub zagros_c
from_owner "$(reship '{"owner_site":"zagros_a"}' '["PLATFORM-ADMIN"]')" >/dev/null
check "a re-issue keeps PLATFORM-ADMIN the row held here" "$(q "SELECT metadata_public->'groups' FROM identities WHERE id = '$X';")" '["PLATFORM-ADMIN"]'
cleardue; mkat "$X" '{"owner_site":"zagros_a"}'
from_owner "$(reship '{"owner_site":"zagros_a"}' '["PLATFORM-ADMIN"]')" >/dev/null
check "a re-issue that adds PLATFORM-ADMIN from a site that is not the hub: stripped" "$(q "SELECT metadata_public->'groups' FROM identities WHERE id = '$X';")" '[]'
sethub zagros_a
cleardue
q "SELECT spock.sub_drop('sub_a_to_b', true); DELETE FROM goat_reseed_copy;" >/dev/null

if (( fails > 0 )); then
  echo "== $fails case(s) failed"
  exit 1
fi
echo "== all cases passed"
