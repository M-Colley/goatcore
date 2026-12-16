#!/usr/bin/env bash
# Unit cases for a person's last activity at each site
# (docs/design/phoenix-provenance.md §4): goat_identity_seen
# (ops/postgres/spock/identity-seen/kratos.sql), its record trigger on
# public.sessions and goat_identity_seen_start()
# (ops/postgres/spock/hub-authority/kratos.sql), in one postgres-spock container,
# no replication. A site is a Spock node named <site>_kratos, as
# ory-narrow-repset names it; a goatnet of one site has no node.
#
# Usage (Linux Docker, CI):  IMAGE=postgres-spock:smoke ./identity-seen.sh
#   UNIT_CONTAINER names the container (default identity-seen-unit-<pid>).

set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../../../../.." && pwd)"
IMAGE="${IMAGE:?set IMAGE to a postgres-spock image}"
C="${UNIT_CONTAINER:-identity-seen-unit-$$}"
GUARD="$REPO/ops/postgres/spock/hub-authority/kratos.sql"
TABLE="$REPO/ops/postgres/spock/identity-seen/kratos.sql"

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

q() { # q <sql>   in database kratos, as postgres
  docker exec -i "$C" psql -U postgres -d kratos -v ON_ERROR_STOP=1 -tAXq -c "$1"
}
as_kratos() { # as_kratos <sql>   as a login role with rights on sessions only
  docker exec -i -e PGPASSWORD=unit-not-secret "$C" \
    psql -h 127.0.0.1 -U kratos_app -d kratos -v ON_ERROR_STOP=1 -tAXq -c "$1"
}
load() { # load <file>
  docker exec -i "$C" psql -U postgres -d kratos -v ON_ERROR_STOP=1 -q -1 \
    -c "SET client_min_messages = warning;" -f - < "$1"
}
[[ "$(docker exec "$C" psql -U postgres -tAXq -c "SELECT 1 FROM pg_database WHERE datname = 'kratos';")" == 1 ]] \
  || docker exec "$C" psql -U postgres -v ON_ERROR_STOP=1 -q -c "CREATE DATABASE kratos;"
q "CREATE EXTENSION IF NOT EXISTS spock;"
q "CREATE TABLE identities (id uuid PRIMARY KEY DEFAULT gen_random_uuid(), metadata_public jsonb);"
load "$GUARD"   # installs before Kratos has made public.sessions
q "CREATE TABLE sessions (id uuid PRIMARY KEY DEFAULT gen_random_uuid(), identity_id uuid NOT NULL,
     issued_at timestamp NOT NULL, expires_at timestamp, authenticated_at timestamp);"   # UTC without zone, as Kratos
q "CREATE ROLE kratos_app LOGIN PASSWORD 'unit-not-secret'; GRANT USAGE ON SCHEMA public TO kratos_app;
   GRANT SELECT, INSERT, UPDATE, DELETE ON sessions TO kratos_app;"
load "$GUARD"   # and before goat_identity_seen exists (hub-authority-deploy.yml)
load "$TABLE"
load "$TABLE"   # a second install keeps everything as it is
load "$GUARD"

fails=0
check() { # check <what> <got> <want>
  if [[ "$2" == "$3" ]]; then
    echo "  ok    $1 = $3"
  else
    echo "  FAIL  $1: got '$2', want '$3'"
    fails=$((fails + 1))
  fi
}
node() { # node <spock node name, or empty for none>
  q "SELECT spock.node_drop(node_name, true) FROM spock.node;" >/dev/null
  [[ -z "$1" ]] || q "SELECT spock.node_create('$1', 'host=unit dbname=kratos');" >/dev/null
}
state() { q "SELECT tgenabled FROM pg_trigger WHERE tgname = 'goat_identity_seen_record';"; }
seen() { # seen <identity> <site>  -> its date, or none
  local d; d=$(q "SELECT seen_on FROM goat_identity_seen WHERE identity_id = '$1' AND site = '$2';")
  echo "${d:-none}"
}
login() { # login <identity> <issued_at>   as Kratos writes a session
  as_kratos "INSERT INTO sessions (identity_id, issued_at) VALUES ('$1', '$2');" >/dev/null
}
P=11111111-1111-4111-8111-111111111111
R=22222222-2222-4222-8222-222222222222
S=33333333-3333-4333-8333-333333333333

echo "== created disabled; installs keep its state"
check "the trigger after install" "$(state)" D
node zagros_b_kratos
login "$P" '2026-12-01 09:00'
check "a login while it is off writes nothing" "$(q "SELECT count(*) FROM goat_identity_seen;")" 0

echo "== goat_identity_seen_start(): seed from this site's sessions, then on"
login "$P" '2026-12-03 09:00'
login "$R" '2026-11-20 09:00'
# A login in flight when start begins: start waits for it, and the seed has it.
Q=77777777-7777-4777-8777-777777777777
as_kratos "INSERT INTO sessions (identity_id, issued_at) VALUES ('$Q', '2026-12-04 09:00'); SELECT pg_sleep(3);" >/dev/null &
writer=$!
sleep 1
check "start at zagros_b" "$(q "SELECT goat_identity_seen_start();")" started
wait "$writer"
check "seed: a login committed while start waited" "$(seen "$Q" zagros_b)" 2026-12-04
check "the trigger after start" "$(state)" O
check "seed: the latest session of P" "$(seen "$P" zagros_b)" 2026-12-03
check "seed: R" "$(seen "$R" zagros_b)" 2026-11-20
check "start again" "$(q "SELECT goat_identity_seen_start();")" on
load "$GUARD"
check "a re-install keeps it on" "$(state)" O

echo "== the record trigger"
login "$S" '2026-12-05 10:00'
check "a first login of S" "$(seen "$S" zagros_b)" 2026-12-05
before=$(q "SELECT xmin FROM goat_identity_seen WHERE identity_id = '$S';")
login "$S" '2026-12-05 18:00'
check "a second login the same day writes no new row version" \
  "$(q "SELECT xmin FROM goat_identity_seen WHERE identity_id = '$S';")" "$before"
login "$S" '2026-12-04 10:00'
check "an earlier date never moves it back" "$(seen "$S" zagros_b)" 2026-12-05
login "$S" '2026-12-07 08:00'
check "a later day moves it on" "$(seen "$S" zagros_b)" 2026-12-07
W=66666666-6666-4666-8666-666666666666
as_kratos "SET TimeZone = 'Pacific/Kiritimati'; INSERT INTO sessions (identity_id, issued_at) VALUES ('$W', '2026-12-09 23:30');" >/dev/null
check "the date is the UTC date whatever the session's TimeZone" "$(seen "$W" zagros_b)" 2026-12-09
check "the Kratos role cannot read the table" \
  "$(as_kratos "SELECT count(*) FROM goat_identity_seen;" 2>&1 | grep -c 'permission denied')" 1

echo "== another site's row is kept as it came"
q "SET session_replication_role = replica; INSERT INTO goat_identity_seen VALUES ('$S', 'zagros_a', '2026-12-09');" >/dev/null
login "$S" '2026-12-08 08:00'
check "this site's row" "$(seen "$S" zagros_b)" 2026-12-08
check "zagros_a's row is untouched" "$(seen "$S" zagros_a)" 2026-12-09

echo "== a goatnet of one site: no node, no row, the login still succeeds"
node ''
U=44444444-4444-4444-8444-444444444444
login "$U" '2026-12-08 08:00'
check "the login's session" "$(q "SELECT count(*) FROM sessions WHERE identity_id = '$U';")" 1
check "no row for U" "$(q "SELECT count(*) FROM goat_identity_seen WHERE identity_id = '$U';")" 0
q "ALTER TABLE sessions DISABLE TRIGGER goat_identity_seen_record;" >/dev/null
check "start with no node" "$(q "SELECT goat_identity_seen_start();")" no-node
check "no seed with no node" "$(q "SELECT count(*) FROM goat_identity_seen WHERE identity_id = '$U';")" 0

echo "== the apply of a replicated session does not fire it"
node zagros_b_kratos
V=55555555-5555-4555-8555-555555555555
q "SET session_replication_role = replica; INSERT INTO sessions (identity_id, issued_at) VALUES ('$V', '2026-12-08 08:00');" >/dev/null
check "no row for a session the apply wrote" "$(q "SELECT count(*) FROM goat_identity_seen WHERE identity_id = '$V';")" 0

if (( fails > 0 )); then
  echo "== $fails case(s) failed"
  exit 1
fi
echo "== all cases passed"
