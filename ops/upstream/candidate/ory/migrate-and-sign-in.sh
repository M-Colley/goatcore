#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
#
# migrate-and-sign-in.sh: Ory candidate row (ADR 1262, upstream-upgrade-process.md §4;
# ADR 1324 decision 9). Schema migration forward on a copy, then sign-in end to end.
#
# On a throwaway PostgreSQL, the current Kratos and Hydra create their schemas and
# the row seeds an identity with a password and an OAuth2 client. With a dump
# directory (kratos.sql and hydra.sql, from pg_dump of a site), the row restores
# those instead and reads the identity and client from CANDIDATE_IDENTIFIER,
# CANDIDATE_PASSWORD, CANDIDATE_CLIENT_ID and CANDIDATE_CLIENT_SECRET. Then the
# candidate images migrate both databases forward and start on the result, and:
#   - the identity signs in through Kratos's API login flow and whoami answers;
#   - the client gets a client_credentials token from Hydra, and Hydra's admin
#     introspection says it is active.
# Both checks run on the current images first, so a failure after the migration
# is the candidate's. Every check must pass. Needs docker and python3.
#
#   migrate-and-sign-in.sh <kratos-now> <kratos-candidate> <hydra-now> <hydra-candidate> [dump-dir]
# The current images are the ones ops/upstream/deps/ory.yaml pins; the candidates are
# the release under test.
set -uo pipefail

KNOW="${1:?usage: migrate-and-sign-in.sh <kratos-now> <kratos-candidate> <hydra-now> <hydra-candidate> [dump-dir]}"
KCAND="${2:?kratos candidate image}"; HNOW="${3:?hydra current image}"; HCAND="${4:?hydra candidate image}"
DUMP="${5:-}"
DOCKER="${DOCKER:-docker}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TAG="ory-cand-$$"
NET="$TAG-net"
KPUB="${KPUB:-14433}"; KADM="${KADM:-14434}"; HPUB="${HPUB:-14444}"; HADM="${HADM:-14445}"
WORK="$(mktemp -d)"
FAILS=0

cleanup() {
  $DOCKER rm -f --volumes "$TAG-pg" "$TAG-kratos" "$TAG-hydra" >/dev/null 2>&1 || true
  $DOCKER network rm "$NET" >/dev/null 2>&1 || true
  rm -rf "$WORK"
}
trap cleanup EXIT

say() { echo "$*"; }
fail() { echo "  FAIL $*"; FAILS=$((FAILS + 1)); }

$DOCKER network create "$NET" >/dev/null
$DOCKER run -d --name "$TAG-pg" --network "$NET" -e POSTGRES_PASSWORD=cand -e POSTGRES_USER=cand \
  postgres:16-alpine@sha256:a0aa83bb6b608d6d3471e79745b6be0fd25f09d1ae6a2ad87bb4b0074816ffbf >/dev/null
# The image's first server, during init, listens on its socket only and then
# restarts; ready over TCP means the server that stays.
for _ in $(seq 1 60); do $DOCKER exec "$TAG-pg" pg_isready -h 127.0.0.1 -U cand >/dev/null 2>&1 && break; sleep 1; done
$DOCKER exec "$TAG-pg" psql -h 127.0.0.1 -qU cand -v ON_ERROR_STOP=1 -c 'CREATE DATABASE kratos' -c 'CREATE DATABASE hydra' postgres >/dev/null \
  || { echo "[ERROR] creating the databases"; $DOCKER logs "$TAG-pg" 2>&1 | tail -10; exit 1; }

KDSN="postgres://cand:cand@$TAG-pg:5432/kratos?sslmode=disable"
HDSN="postgres://cand:cand@$TAG-pg:5432/hydra?sslmode=disable"
cp "$HERE/kratos.yml" "$HERE/identity.schema.json" "$WORK/"
chmod 755 "$WORK"; chmod 644 "$WORK"/*   # the Ory images run as a non-root user

migrate() {  # migrate <kratos|hydra> <image>
  local dsn; [ "$1" = kratos ] && dsn="$KDSN" || dsn="$HDSN"
  $DOCKER run --rm --network "$NET" -e DSN="$dsn" "$2" migrate sql -e --yes > "$WORK/migrate-$1.log" 2>&1
}

start() {  # start <kratos|hydra> <image>
  $DOCKER rm -f "$TAG-$1" >/dev/null 2>&1 || true
  if [ "$1" = kratos ]; then
    $DOCKER run -d --name "$TAG-kratos" --network "$NET" -e DSN="$KDSN" -v "$WORK":/etc/config/kratos:ro \
      -p "127.0.0.1:$KPUB:4433" -p "127.0.0.1:$KADM:4434" \
      "$2" serve -c /etc/config/kratos/kratos.yml --dev --watch-courier=false >/dev/null || return 1
  else
    $DOCKER run -d --name "$TAG-hydra" --network "$NET" -e DSN="$HDSN" \
      -e URLS_SELF_ISSUER="http://127.0.0.1:$HPUB/" -e SECRETS_SYSTEM=candidate-row-system-secret-0001 \
      -e STRATEGIES_ACCESS_TOKEN=opaque \
      -p "127.0.0.1:$HPUB:4444" -p "127.0.0.1:$HADM:4445" "$2" serve all --dev >/dev/null || return 1
  fi
  local port; [ "$1" = kratos ] && port="$KADM" || port="$HADM"
  python3 "$HERE/ory_client.py" wait "http://127.0.0.1:$port/health/ready" \
    || { $DOCKER logs "$TAG-$1" 2>&1 | tail -20; return 1; }
}

checks() {  # checks <label>
  if printf '%s\n' "$PASS" | python3 "$HERE/ory_client.py" sign-in "http://127.0.0.1:$KPUB" "$IDENT"; then
    say "  PASS $1: identity signs in through Kratos and whoami answers"
  else fail "$1: Kratos sign-in"; $DOCKER logs "$TAG-kratos" 2>&1 | tail -10; fi
  if printf '%s\n' "$CSECRET" | python3 "$HERE/ory_client.py" token "http://127.0.0.1:$HPUB" "http://127.0.0.1:$HADM" "$CID"; then
    say "  PASS $1: client gets a token from Hydra and introspection says active"
  else fail "$1: Hydra client_credentials token"; $DOCKER logs "$TAG-hydra" 2>&1 | tail -10; fi
}

say "== Ory candidate: Kratos $KNOW -> $KCAND, Hydra $HNOW -> $HCAND${DUMP:+, from $DUMP}"
if [ -n "$DUMP" ]; then
  for db in kratos hydra; do
    $DOCKER exec -i "$TAG-pg" psql -h 127.0.0.1 -qU cand -v ON_ERROR_STOP=1 "$db" < "$DUMP/$db.sql" >/dev/null \
      || { echo "[ERROR] restoring $DUMP/$db.sql"; exit 1; }
  done
  IDENT="${CANDIDATE_IDENTIFIER:?with a dump, name the identity}"; PASS="${CANDIDATE_PASSWORD:?}"
  CID="${CANDIDATE_CLIENT_ID:?with a dump, name the client}"; CSECRET="${CANDIDATE_CLIENT_SECRET:?}"
else
  migrate kratos "$KNOW" || { echo "[ERROR] $KNOW migrate"; tail -20 "$WORK/migrate-kratos.log"; exit 1; }
  migrate hydra "$HNOW" || { echo "[ERROR] $HNOW migrate"; tail -20 "$WORK/migrate-hydra.log"; exit 1; }
fi
start kratos "$KNOW" || { echo "[ERROR] $KNOW does not start"; exit 1; }
start hydra "$HNOW" || { echo "[ERROR] $HNOW does not start"; exit 1; }
if [ -z "$DUMP" ]; then
  IDENT="candidate@example.invalid"; PASS="cand-$(od -An -N12 -tx1 /dev/urandom | tr -d ' \n')"
  printf '%s\n' "$PASS" | python3 "$HERE/ory_client.py" seed-identity "http://127.0.0.1:$KADM" "$IDENT" || { echo "[ERROR] seeding the identity"; exit 1; }
  CSECRET="cand-$(od -An -N24 -tx1 /dev/urandom | tr -d ' \n')"
  CID="$(CANDIDATE_CLIENT_SECRET="$CSECRET" python3 "$HERE/ory_client.py" seed-client "http://127.0.0.1:$HADM")" \
    && [ -n "$CID" ] || { echo "[ERROR] seeding the client"; exit 1; }
fi
checks "current images"
[ "$FAILS" -eq 0 ] || { echo "[ERROR] the current images fail the checks; the row proves nothing about the candidate"; exit 1; }

$DOCKER rm -f "$TAG-kratos" "$TAG-hydra" >/dev/null
if migrate kratos "$KCAND"; then say "  PASS Kratos schema migrates forward with $KCAND"
else fail "Kratos migration with $KCAND"; tail -20 "$WORK/migrate-kratos.log"; fi
if migrate hydra "$HCAND"; then say "  PASS Hydra schema migrates forward with $HCAND"
else fail "Hydra migration with $HCAND"; tail -20 "$WORK/migrate-hydra.log"; fi
[ "$FAILS" -eq 0 ] || { echo "[FAIL] $FAILS check(s) failed"; exit 1; }
start kratos "$KCAND" || { echo "[FAIL] $KCAND does not start on the migrated database"; exit 1; }
start hydra "$HCAND" || { echo "[FAIL] $HCAND does not start on the migrated database"; exit 1; }
checks "candidate images"

if [ "$FAILS" -ne 0 ]; then echo "[FAIL] $FAILS check(s) failed"; exit 1; fi
echo "[PASS] both schemas migrate forward and sign-in works on the candidate"
