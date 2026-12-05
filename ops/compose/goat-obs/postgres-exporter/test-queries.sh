#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# queries.yml against the postgres-exporter image goat-obs runs, and a real
# PostgreSQL 16 with three databases: one whose spock.exception_log the login
# may read (two rows), one whose log it may not, one with no Spock at all.
#
#   ops/compose/goat-obs/postgres-exporter/test-queries.sh     (docker; DOCKER=podman works)
#
# Passes when: the readable database reports its two rows and readable 1; the
# unreadable one reports readable 0 and no count (NaN); the database without Spock
# reports nothing; and the scrape has no error.
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
DOCKER="${DOCKER:-docker}"
EXPORTER="$(sed -n 's/^ *image: \(quay.io\/prometheuscommunity\/postgres-exporter[^ ]*\).*/\1/p' "$HERE/../docker-compose.yml" | head -n 1)"
PG="${PG_IMAGE:-docker.io/library/postgres:16}"
N=goat-obs-pgq-$$
cleanup() { "$DOCKER" rm -fv "$N-pg" "$N-exp" >/dev/null 2>&1; "$DOCKER" network rm "$N" >/dev/null 2>&1; true; }
trap cleanup EXIT
fails=0
ok()  { echo "ok   $1"; }
bad() { echo "FAIL $1"; fails=$((fails+1)); }
q() { "$DOCKER" exec -u postgres "$N-pg" psql -X -q -At -v ON_ERROR_STOP=1 -d "$1" -c "$2"; }

"$DOCKER" network create "$N" >/dev/null
"$DOCKER" run -d --name "$N-pg" --network "$N" -e POSTGRES_PASSWORD=t "$PG" >/dev/null
for _ in $(seq 1 60); do q postgres "SELECT 1" >/dev/null 2>&1 && break; sleep 1; done
sleep 3
for _ in $(seq 1 30); do q postgres "SELECT 1" >/dev/null 2>&1 && break; sleep 1; done
for s in "CREATE ROLE monitoring LOGIN PASSWORD 'm'" "GRANT pg_monitor TO monitoring" "CREATE DATABASE netbird" "CREATE DATABASE hydra" "CREATE DATABASE other"; do
  q postgres "$s" >/dev/null || { echo "FAIL setup: $s"; exit 1; }
done
for db in netbird hydra; do
  q "$db" "CREATE SCHEMA spock; CREATE TABLE spock.exception_log (id int)" >/dev/null
done
q netbird "INSERT INTO spock.exception_log VALUES (1), (2); GRANT USAGE ON SCHEMA spock TO monitoring; GRANT SELECT ON spock.exception_log TO monitoring" >/dev/null

"$DOCKER" run -d --name "$N-exp" --network "$N" \
  -v "$HERE/queries.yml:/etc/postgres-exporter/queries.yml:ro" \
  -e "DATA_SOURCE_NAME=postgresql://monitoring:m@$N-pg:5432/postgres?sslmode=disable" \
  -e PG_EXPORTER_EXTEND_QUERY_PATH=/etc/postgres-exporter/queries.yml \
  -e PG_EXPORTER_AUTO_DISCOVER_DATABASES=true \
  -e PG_EXPORTER_EXCLUDE_DATABASES=template0,template1 \
  "$EXPORTER" >/dev/null
m=""
for _ in $(seq 1 30); do
  m="$("$DOCKER" run --rm --network "$N" "$PG" bash -c "exec 3<>/dev/tcp/$N-exp/9187 && printf 'GET /metrics HTTP/1.0\r\n\r\n' >&3 && cat <&3" 2>/dev/null | tr -d '\r')"
  grep -q '^pg_exporter_last_scrape_error' <<<"$m" && break
  sleep 2
done
val() { grep -E "^$1(\{| )" <<<"$m" | grep -F "$2" | awk '{print $NF}'; }
[[ "$(val spock_exceptions_total 'datname="netbird"')" == 2 && "$(val spock_exceptions_readable 'datname="netbird"')" == 1 ]] \
  && ok "a readable log reports its rows" || bad "netbird: $(grep 'datname="netbird"' <<<"$m" | grep spock_)"
h="$(val spock_exceptions_total 'datname="hydra"')"
[[ "$(val spock_exceptions_readable 'datname="hydra"')" == 0 && ( -z "$h" || "$h" == NaN ) ]] \
  && ok "an unreadable log reports readable 0 and no count" || bad "hydra: $(grep 'datname="hydra"' <<<"$m" | grep spock_)"
[[ -z "$(grep 'datname="other"' <<<"$m" | grep spock_)" ]] && ok "a database without Spock reports nothing" || bad "other reported a Spock series"
[[ "$(val pg_exporter_last_scrape_error '')" == 0 ]] && ok "the scrape has no error" || bad "pg_exporter_last_scrape_error $(val pg_exporter_last_scrape_error '')"
if [[ "$fails" -ne 0 ]]; then echo "[goat-obs postgres-exporter queries] FAIL ($fails)"; "$DOCKER" logs "$N-exp" 2>&1 | tail -5; exit 1; fi
echo "[goat-obs postgres-exporter queries] PASS"
