#!/usr/bin/env bash
# Unit cases for the hub's join authorization (ADR 1205 D9, ADR 1309,
# ops/postgres/spock/hub-authority/netbird.sql) in one postgres-spock
# container, no replication.
#
# goat_hub_admit_problem(body) names what is wrong with an admit_site's body,
# or is NULL when it admits now. goat_hub_authorized(node) is true for a node
# with an applied, unexpired admit_site, or, once the node was ever severed,
# only with an applied restore_site later than its last sever_site. Directives
# this site did not record 'applied' count for nothing, and a subject matches
# exactly, never as a prefix.
#
# Usage (Linux Docker, CI):  IMAGE=postgres-spock:smoke ./admit.sh
#   UNIT_CONTAINER names the container (default hub-authority-admit-<pid>).

set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../../../../.." && pwd)"
IMAGE="${IMAGE:?set IMAGE to a postgres-spock image}"
C="${UNIT_CONTAINER:-hub-authority-admit-$$}"
LEDGER="$REPO/ops/postgres/spock/hub-authority/netbird.sql"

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

q() { # q <sql>   in database netbird
  docker exec -i "$C" psql -U postgres -d netbird -v ON_ERROR_STOP=1 -tAXq -c "$1"
}
[[ "$(docker exec "$C" psql -U postgres -tAXq -c "SELECT 1 FROM pg_database WHERE datname = 'netbird';")" == 1 ]] \
  || docker exec "$C" psql -U postgres -v ON_ERROR_STOP=1 -q -c "CREATE DATABASE netbird;"
q "CREATE EXTENSION IF NOT EXISTS spock;"
docker exec -i "$C" psql -U postgres -d netbird -v ON_ERROR_STOP=1 -q \
  -c "SET client_min_messages = warning;" -f - < "$LEDGER"

fails=0
check() { # check <what> <got> <want>
  if [[ "$2" == "$3" ]]; then
    echo "  ok    $1 = $3"
  else
    echo "  FAIL  $1: got '$2', want '$3'"
    fails=$((fails + 1))
  fi
}
problem() { q "SELECT coalesce(goat_hub_admit_problem('$1'::jsonb), 'none');"; }
# directive <kind> <subject> <body> <at offset from now> <verdict or empty>
directive() {
  local id
  id=$(q "INSERT INTO goat_hub_directives (kind, subject, body, at)
          VALUES ('$1', '$2', '$3'::jsonb, now() + interval '$4') RETURNING id;")
  [[ -z "$5" ]] || q "INSERT INTO goat_hub_directive_applied (id, verdict) VALUES ('$id', '$5');" >/dev/null
}
authorized() { q "SELECT goat_hub_authorized('$1');"; }
LATER="$(q "SELECT (now() + interval '7 days')::text;")"
EARLIER="$(q "SELECT (now() - interval '1 day')::text;")"

echo "== goat_hub_admit_problem"
check "a reason and a later expiry" "$(problem "{\"reason\": \"new site\", \"expires\": \"$LATER\"}")" none
check "expiry in Z" "$(problem '{"reason": "r", "expires": "2999-01-01T00:00:00Z"}')" none
check "no reason" "$(problem "{\"expires\": \"$LATER\"}")" "body.reason is missing or empty"
check "blank reason" "$(problem "{\"reason\": \"  \", \"expires\": \"$LATER\"}")" "body.reason is missing or empty"
check "reason not a string" "$(problem "{\"reason\": 1, \"expires\": \"$LATER\"}")" "body.reason is missing or empty"
check "expiry without offset" "$(problem '{"reason": "r", "expires": "2999-01-01T00:00:00"}')" \
  "body.expires is not a time with its offset, e.g. 2026-12-15T00:00:00+00:00"
check "expiry not a time" "$(problem '{"reason": "r", "expires": "soon+01"}')" "body.expires is not a time: soon+01"
got="$(problem "{\"reason\": \"r\", \"expires\": \"$EARLIER\"}")"
check "past expiry" "${got%% *}" expired

echo "== goat_hub_authorized"
check "no directive" "$(authorized site_c)" f
directive admit_site site_c "{\"reason\": \"r\", \"expires\": \"$LATER\"}" '-1 hour' ''
check "admit_site not yet applied here" "$(authorized site_c)" f
directive admit_site site_c "{\"reason\": \"r\", \"expires\": \"$LATER\"}" '-1 hour' refused_origin
check "admit_site refused_origin" "$(authorized site_c)" f
directive admit_site site_c "{\"reason\": \"r\", \"expires\": \"$LATER\"}" '-1 hour' applied
check "applied admit_site" "$(authorized site_c)" t
check "applied admit_site, read with a catalog-only search path (join-readiness.yml)" \
  "$(q "SET search_path = pg_catalog, pg_temp; SELECT public.goat_hub_authorized('site_c');")" t
check "a prefix of the subject" "$(authorized site)" f
check "the subject with a suffix" "$(authorized site_c_kratos)" f

directive admit_site site_d "{\"reason\": \"r\", \"expires\": \"$EARLIER\"}" '-2 days' applied
check "applied admit_site past its expiry" "$(authorized site_d)" f

directive sever_site site_c '{}' '-30 minutes' applied
check "severed after its admit" "$(authorized site_c)" f
directive admit_site site_c "{\"reason\": \"again\", \"expires\": \"$LATER\"}" '-20 minutes' applied
check "a later admit_site does not readmit a severed node" "$(authorized site_c)" f
directive restore_site site_c '{}' '-10 minutes' failed
check "a failed restore_site" "$(authorized site_c)" f
directive restore_site site_c '{}' '-5 minutes' applied
check "restore_site after the sever" "$(authorized site_c)" t
directive sever_site site_c '{}' '-1 minute' applied
check "severed again after the restore" "$(authorized site_c)" f

directive restore_site site_e '{}' '-1 hour' applied
check "restore_site with no sever and no admit" "$(authorized site_e)" f

if [[ "$fails" -gt 0 ]]; then
  echo "FAIL: $fails case(s)"; exit 1
fi
echo "PASS hub-authority admit"
