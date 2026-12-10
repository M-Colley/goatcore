#!/usr/bin/env bash
# Unit cases for the mesh peer provenance record (ADR 1237,
# docs/design/phoenix-provenance.md §3) and the per-site user logins
# (inventory row N6) in one postgres-spock container:
# goat_peer_provenance, goat_user_login_seen and their triggers from
# ops/postgres/spock/network-serial/netbird.sql, and the backfill SQL of
# ops/ansible/roles/spock-mesh-peering/tasks/peer-provenance-backfill.yml, read
# from the role file so the shipped text is what runs.
#
# Usage (Linux Docker, CI):  IMAGE=postgres-spock:smoke bash peer-provenance.sh
set -euo pipefail

REPO="$(cd "$(dirname "$0")/../../../../.." && pwd)"
IMAGE="${IMAGE:?set IMAGE to a postgres-spock image}"
C="${UNIT_CONTAINER:-peer-provenance-unit-$$}"
SQL="$REPO/ops/postgres/spock/network-serial/netbird.sql"
BACKFILL="$REPO/ops/ansible/roles/spock-mesh-peering/tasks/peer-provenance-backfill.yml"
PGO='-c search_path=pg_catalog,pg_temp -c restrict_nonsystem_relation_kind=view,foreign-table -c standard_conforming_strings=on -c role=none'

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

q() { # q <database> <sql>: as the role runs it, names resolved from pg_catalog only
  docker exec -i -e PGOPTIONS="$PGO" "$C" psql -U postgres -d "$1" -v ON_ERROR_STOP=1 -tAXq -c "$2"
}
raw() { # raw <database> <sql>: the database's own search path
  docker exec -i "$C" psql -U postgres -d "$1" -v ON_ERROR_STOP=1 -tAXq -c "$2"
}
for db in netbird netbird_events; do
  [[ "$(raw postgres "SELECT 1 FROM pg_database WHERE datname = '$db';")" == 1 ]] || raw postgres "CREATE DATABASE $db;"
done

# NetBird's tables as far as the file reads them.
raw netbird "SET client_min_messages = warning; CREATE EXTENSION IF NOT EXISTS spock;
  CREATE TABLE accounts (id text PRIMARY KEY, network_serial bigint NOT NULL DEFAULT 0);
  CREATE TABLE setup_keys (id text PRIMARY KEY, used_times integer NOT NULL DEFAULT 0, usage_limit integer NOT NULL DEFAULT 0);
  CREATE TABLE peers (id text PRIMARY KEY, account_id text NOT NULL);
  CREATE TABLE users (id text PRIMARY KEY, last_login timestamptz);"
install() {
  docker exec -i "$C" psql -U postgres -d netbird -v ON_ERROR_STOP=1 -q \
    -c "SET client_min_messages = warning;" -f - < "$SQL"
}
install
install

fails=0
check() { # check <what> <got> <want>
  if [[ "$2" == "$3" ]]; then
    echo "  ok    $1 = $3"
  else
    echo "  FAIL  $1: got '$2', want '$3'"
    fails=$((fails + 1))
  fi
}
row() { raw netbird "SELECT coalesce((SELECT created_site FROM goat_peer_provenance WHERE peer_id = '$1'), 'none');"; }

# The role's statements, read from its file.
read_sql() { # read_sql <task name fragment>: the task's SQL (stdin, else its last argv)
  python3 -I - "$BACKFILL" "$1" <<'PY'
import sys, yaml
tasks = yaml.safe_load(open(sys.argv[1]))
t = next(t for t in tasks if sys.argv[2] in t["name"])
c = t["ansible.builtin.command"]
sys.stdout.write(c.get("stdin") or c["argv"][-1])
PY
}

echo "the trigger"
check "the record trigger after install" "$(q netbird "$(read_sql "trigger's state")")" D
raw netbird "SELECT spock.node_create(node_name := 'zagros_b', dsn := 'host=127.0.0.1 dbname=netbird user=postgres');" >/dev/null
raw netbird "INSERT INTO peers VALUES ('while-off', 'acc');"
check "a peer enrolled before every site has the table" "$(row while-off)" none
q netbird "$(read_sql 'turn the record trigger on')" >/dev/null
check "the record trigger once turned on" "$(q netbird "$(read_sql "trigger's state")")" O
install
check "the record trigger after netbird.sql runs again" "$(q netbird "$(read_sql "trigger's state")")" O
raw netbird "SELECT spock.node_drop(node_name := 'zagros_b');" >/dev/null
raw netbird "INSERT INTO peers VALUES ('before-node', 'acc');"
check "a peer enrolled before the database has a node" "$(row before-node)" none
raw netbird "SELECT spock.node_create(node_name := 'zagros_b', dsn := 'host=127.0.0.1 dbname=netbird user=postgres');" >/dev/null
raw netbird "INSERT INTO peers VALUES ('at-b', 'acc');"
check "a peer enrolled here" "$(row at-b)" zagros_b
raw netbird "SET session_replication_role = replica; INSERT INTO peers VALUES ('from-a', 'acc');"
check "a peer Spock applies from another site" "$(row from-a)" none
got=$(raw netbird "UPDATE goat_peer_provenance SET created_site = 'zagros' WHERE peer_id = 'at-b';" 2>&1 || true)
check "an update is refused" "$([[ "$got" == *"never updated"* ]] && echo refused || echo "$got")" refused
got=$(raw netbird "SET session_replication_role = replica; UPDATE goat_peer_provenance SET created_site = 'zagros' WHERE peer_id = 'at-b';" 2>&1 || true)
check "an update is refused in Spock's apply" "$([[ "$got" == *"never updated"* ]] && echo refused || echo "$got")" refused
check "the row after both refusals" "$(row at-b)" zagros_b
raw netbird "DELETE FROM peers WHERE id = 'at-b';"
check "a deleted peer's row stays" "$(row at-b)" zagros_b

echo "the user logins"
login() { raw netbird "SELECT coalesce(to_char(last_login AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI'), 'none') FROM users WHERE id = '$1';"; }
seen() { raw netbird "SELECT coalesce((SELECT to_char(last_login AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI') FROM goat_user_login_seen WHERE site = '$1' AND user_id = '$2'), 'none');"; }
check "the login record trigger after install" "$(q netbird "$(read_sql "user logins: the record trigger's state")")" D
raw netbird "INSERT INTO users VALUES ('u1', NULL);
  UPDATE users SET last_login = '2026-05-01T10:00:00Z' WHERE id = 'u1';"
check "a login saved while the trigger is off" "$(seen zagros_b u1)" none
q netbird "$(read_sql 'user logins: turn the record trigger on')" >/dev/null
check "the login record trigger once turned on" "$(q netbird "$(read_sql "user logins: the record trigger's state")")" O
install
check "the login record trigger after netbird.sql runs again" "$(q netbird "$(read_sql "user logins: the record trigger's state")")" O
raw netbird "UPDATE users SET last_login = '2026-05-02T10:00:00Z' WHERE id = 'u1';"
check "a login saved here" "$(seen zagros_b u1)" "2026-05-02 10:00"
raw netbird "UPDATE users SET last_login = NULL WHERE id = 'u1';"
check "a save without a login keeps the login (floor)" "$(login u1)" "2026-05-02 10:00"
raw netbird "UPDATE users SET last_login = '2026-04-01T00:00:00Z' WHERE id = 'u1';"
check "a save of an older login keeps the later one (floor)" "$(login u1)" "2026-05-02 10:00"
raw netbird "SET session_replication_role = replica; UPDATE users SET last_login = NULL WHERE id = 'u1';"
check "a row Spock applies keeps the login (floor)" "$(login u1)" "2026-05-02 10:00"
check "Spock's apply records nothing here" "$(seen zagros_b u1)" "2026-05-02 10:00"
raw netbird "SET session_replication_role = replica;
  INSERT INTO goat_user_login_seen VALUES ('zagros', 'u1', '2026-05-03T09:00:00Z');"
check "a later login from another site raises it" "$(login u1)" "2026-05-03 09:00"
raw netbird "SET session_replication_role = replica;
  UPDATE goat_user_login_seen SET last_login = '2026-01-01T00:00:00Z' WHERE site = 'zagros' AND user_id = 'u1';"
check "an earlier login from another site does not lower it" "$(login u1)" "2026-05-03 09:00"
check "the raise is not recorded as this site's login" "$(seen zagros_b u1)" "2026-05-02 10:00"

echo "the backfill"
raw netbird "INSERT INTO goat_peer_provenance (peer_id, account_id, created_site) VALUES ('placed-at-a', 'acc', 'zagros');
  SET session_replication_role = replica;
  INSERT INTO peers VALUES ('old-key', 'acc'), ('old-user', 'acc'), ('no-event', 'acc'), ('placed-at-a', 'acc'), ('other-account', 'acc');"
raw netbird_events "CREATE TABLE events (id bigserial PRIMARY KEY, \"timestamp\" timestamptz, activity integer,
    initiator_id text, target_id text, account_id text, meta text);
  INSERT INTO events (\"timestamp\", activity, target_id, account_id) VALUES
    ('2026-01-01T00:00:00Z', 1, 'old-key', 'acc'),
    ('2026-03-01T00:00:00Z', 0, 'old-key', 'acc'),
    ('2026-02-01T00:00:00Z', 0, 'old-user', 'acc'),
    ('2026-02-02T00:00:00Z', 1, 'deleted', 'acc'),
    ('2026-02-03T00:00:00Z', 5, 'no-event', 'acc'),
    ('2026-02-04T00:00:00Z', 1, 'placed-at-a', 'acc'),
    ('2026-02-05T00:00:00Z', 1, 'other-account', 'acc2');"

check "the events database is found" "$(q netbird "$(read_sql 'keeps NetBird')")" t
events=$(q netbird_events "$(read_sql 'activity store says')")
write_sql=$(read_sql 'write a row')
write_sql=${write_sql//"{{ spock_mesh_peer_provenance_events.stdout | trim }}"/$events}
[[ "$write_sql" != *"{{"* ]] || { echo "  FAIL  the write task's SQL still holds a template expression"; exit 1; }
check "rows the backfill writes" "$(q netbird "$write_sql")" 2
check "rows a second run writes" "$(q netbird "$write_sql")" 0
check "a peer added with a setup key, at its first event" \
  "$(raw netbird "SELECT created_site || ' ' || to_char(created_at AT TIME ZONE 'UTC', 'YYYY-MM-DD') FROM goat_peer_provenance WHERE peer_id = 'old-key';")" \
  "zagros_b 2026-01-01"
check "a peer added by a user" "$(row old-user)" zagros_b
check "a peer no peer-added event names" "$(row no-event)" none
check "a peer whose event names another account" "$(row other-account)" none
check "a peer another site placed keeps that site" "$(row placed-at-a)" zagros
check "a deleted peer gets no row" "$(row deleted)" none

if (( fails > 0 )); then
  echo "peer-provenance: $fails case(s) failed"
  exit 1
fi
echo "peer-provenance: all cases pass"
