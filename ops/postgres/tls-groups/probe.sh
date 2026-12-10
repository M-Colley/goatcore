#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
#
# probe.sh: the key-exchange group database replication between machines
# (hop 9) negotiates, measured on a real logical-replication subscription
# through a relay that reads each TLS handshake (pg_hello_relay.py). ADR 1325;
# docs/design/validated-encryption-every-hop.md section 7.2, hop 9.
#
#   probe.sh --pg16-image IMAGE --pg18-image IMAGE
#
# --pg16-image  a postgres-spock image (Postgres 16) built from this tree:
#               its entrypoint carries the switch
# --pg18-image  a pgEdge Postgres 18 image with Spock, the server end ADR 1325
#               names for the hybrid group
#
# The subscriber is always the Postgres 16 image, started as a host with
# postgres_tls on starts postgres-a: GOAT_PG_TLS=on, and
# ops/ansible/files/postgres-a-openssl-pq-groups.cnf in /svid, where
# tasks/postgres-a-tls.yml copies it. Its entrypoint makes that file the
# server's OPENSSL_CONF, so libpq in its subscriptions (the same
# libpq.so.5.16 the walreceiver and Spock link) offers SecP256r1MLKEM768
# first. Every measured connection is opened by the subscriber's server
# process, which descends from the entrypoint: the subscription's, and two
# through dblink. The relay runs inside the subscriber's container; each of
# those connections goes through it, with sslmode=verify-full.
#
# Parts, each printed PASS or FAIL (INFO lines record versions and settings):
#   S. The switch in the entrypoint: with GOAT_PG_TLS=on the server process
#      has OPENSSL_CONF=/svid/openssl-pq-groups.cnf; with GOAT_PG_TLS unset
#      it has none; with GOAT_PG_TLS=on and no file it refuses to start
#      (exit 66) and names the file.
#   A. Publisher on Postgres 16, started the same way. Postgres 16 sets
#      its server's groups from ssl_ecdh_curve (default prime256v1) after the
#      configuration is read, so every connection ends on secp256r1 after a
#      HelloRetryRequest; postgres-spock refuses pgoutput, so the connections
#      are the subscriber server's own, through dblink.
#   B. Postgres 16 started with ssl_ecdh_curve=SecP256r1MLKEM768 does not
#      start, and says why: the setting takes one classical curve name.
#   C. Publisher on Postgres 18 with
#      ssl_groups=SecP256r1MLKEM768:prime256v1:secp384r1: every connection,
#      the subscription's and dblink's, ends on SecP256r1MLKEM768 with no
#      HelloRetryRequest, and a row replicates.
#   D. The switch off: a client with no OPENSSL_CONF offers the image's
#      crypto policy, X25519 first, no hybrid; against the Postgres 18
#      publisher of C it ends on secp256r1 after a HelloRetryRequest.
#   E. A client offering only X25519MLKEM768 is refused by the Postgres 18
#      publisher of C: X25519MLKEM768 is not in its list (ADR 1305 decision 1).
#
# Exits 0 only when every part passes. Needs docker and openssl on the host
# (for a throwaway P-256 CA and server certificate), bash 3.2.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/../../.." && pwd)"
CNF="$ROOT/ops/ansible/files/postgres-a-openssl-pq-groups.cnf"
RELAY="$HERE/pg_hello_relay.py"

PG16_IMAGE=""
PG18_IMAGE=""
while [ "$#" -gt 0 ]; do
  case "$1" in
    --pg16-image) PG16_IMAGE="$2"; shift 2 ;;
    --pg18-image) PG18_IMAGE="$2"; shift 2 ;;
    *) echo "probe.sh: unknown argument $1" >&2; exit 64 ;;
  esac
done
[ -n "$PG16_IMAGE" ] && [ -n "$PG18_IMAGE" ] || {
  echo "usage: probe.sh --pg16-image IMAGE --pg18-image IMAGE" >&2; exit 64; }

PW="probe-$(od -An -N8 -tx1 /dev/urandom | tr -d ' \n')"
NET="pg-tls-groups-$$"
SERVER="pg-server"
SUB="pg-sub-$$"
WORK="$(mktemp -d)"
FAILS=0

cleanup() {
  docker rm -f "$SERVER" "$SUB" >/dev/null 2>&1 || true
  docker network rm "$NET" >/dev/null 2>&1 || true
  rm -rf "$WORK"
}
trap cleanup EXIT

pass() { echo "PASS  $*"; }
fail() { echo "FAIL  $*"; FAILS=$((FAILS + 1)); }
info() { echo "INFO  $*"; }

# --- a throwaway CA and the publisher's certificate, P-256 -------------------
mkdir -p "$WORK/certs" "$WORK/probe"
openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 1 \
  -subj "/CN=pg-tls-groups probe CA" -keyout "$WORK/certs/ca.key" \
  -out "$WORK/certs/ca.crt" 2>/dev/null
openssl req -new -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes \
  -subj "/CN=$SERVER" -keyout "$WORK/certs/server.key" \
  -out "$WORK/certs/server.csr" 2>/dev/null
printf 'subjectAltName=DNS:%s\n' "$SERVER" > "$WORK/certs/san.ext"
openssl x509 -req -in "$WORK/certs/server.csr" -CA "$WORK/certs/ca.crt" \
  -CAkey "$WORK/certs/ca.key" -CAcreateserial -days 1 \
  -extfile "$WORK/certs/san.ext" -out "$WORK/certs/server.crt" 2>/dev/null
rm -f "$WORK/certs/ca.key" "$WORK/certs/server.csr" "$WORK/certs/san.ext"
chmod 0644 "$WORK/certs/"*

mkdir -p "$WORK/svid" "$WORK/svid-empty"
cp "$CNF" "$WORK/svid/openssl-pq-groups.cnf"
cp "$RELAY" "$WORK/probe/pg_hello_relay.py"
# Part E's client: the same file with X25519MLKEM768 as its only group.
sed 's/^Groups = .*/Groups = X25519MLKEM768/' "$CNF" > "$WORK/probe/x25519mlkem768-only.cnf"
# Copies the certificates where the image's postgres user owns them (the key
# must be 0600 and owned by the server's user), then runs the image's own
# entrypoint with the arguments after it.
cat > "$WORK/probe/start.sh" <<'EOF'
set -e
mkdir -p /tmp/certs
cp /probe-certs/ca.crt /probe-certs/server.crt /probe-certs/server.key /tmp/certs/
chmod 0600 /tmp/certs/server.key
exec "$@"
EOF
chmod -R a+rX "$WORK"

docker network create "$NET" >/dev/null

entrypoint_of() {
  docker image inspect --format '{{index .Config.Entrypoint 0}}' "$1"
}

PQ_CONF=/svid/openssl-pq-groups.cnf

# start_pg NAME IMAGE SWITCH [postgres -c settings...]
# SWITCH: on (GOAT_PG_TLS=on and the file in /svid), on-nofile (GOAT_PG_TLS=on
# and an empty /svid) or off (GOAT_PG_TLS unset).
start_pg() {
  local name="$1" image="$2" switch="$3"
  shift 3
  local env_conf=() base_conf=()
  case "$switch" in
    on) env_conf=(-e GOAT_PG_TLS=on -e GOAT_PG_TLS_DIR=/svid -v "$WORK/svid:/svid:ro") ;;
    on-nofile) env_conf=(-e GOAT_PG_TLS=on -e GOAT_PG_TLS_DIR=/svid -v "$WORK/svid-empty:/svid:ro") ;;
  esac
  # postgres-spock starts only on its baked configuration, as compose starts it
  # (its first init file refuses a server without Spock preloaded).
  [ "$image" = "$PG16_IMAGE" ] && base_conf=(-c config_file=/etc/postgresql/postgresql.conf)
  docker run -d --name "$name" --network "$NET" \
    -e POSTGRES_PASSWORD="$PW" -e PGDATA=/tmp/pgdata \
    "${env_conf[@]+"${env_conf[@]}"}" \
    -v "$WORK/certs:/probe-certs:ro" -v "$WORK/probe:/probe:ro" \
    --entrypoint /bin/bash "$image" /probe/start.sh "$(entrypoint_of "$image")" \
    postgres "${base_conf[@]+"${base_conf[@]}"}" -c ssl=on -c ssl_cert_file=/tmp/certs/server.crt \
    -c ssl_key_file=/tmp/certs/server.key -c ssl_ca_file=/tmp/certs/ca.crt \
    -c wal_level=logical -c listen_addresses='*' "$@" >/dev/null
}

# wait_ready NAME: 0 once the server answers over TCP, 1 if its container stops.
wait_ready() {
  local name="$1" i=0
  while [ "$i" -lt 90 ]; do
    if [ "$(docker inspect -f '{{.State.Running}}' "$name" 2>/dev/null)" != "true" ]; then
      return 1
    fi
    if docker exec -e PGPASSWORD="$PW" -e "PGOPTIONS=-c search_path=pg_catalog,pg_temp -c restrict_nonsystem_relation_kind=view,foreign-table -c standard_conforming_strings=on -c role=none" "$name" psql -h 127.0.0.1 -U postgres -Atqc 'select 1' >/dev/null 2>&1; then
      return 0
    fi
    sleep 1
    i=$((i + 1))
  done
  return 1
}

# Every psql as postgres carries the options of
# ops/ci/check-postgres-psql-search-path.py, so the probe's SQL names its
# schema: public.probe, public.dblink.

psql_on() {
  local name="$1"
  shift
  docker exec -e PGPASSWORD="$PW" -e "PGOPTIONS=-c search_path=pg_catalog,pg_temp -c restrict_nonsystem_relation_kind=view,foreign-table -c standard_conforming_strings=on -c role=none" "$name" psql -h 127.0.0.1 -U postgres -v ON_ERROR_STOP=1 -Atq "$@"
}

CONNINFO="host=$SERVER hostaddr=127.0.0.1 port=6543 user=postgres dbname=postgres sslmode=verify-full sslrootcert=/tmp/certs/ca.crt gssencmode=disable"

# start_subscriber: the Postgres 16 subscriber with the switch on, and the
# relay inside it, listening on 127.0.0.1:6543.
start_subscriber() {
  start_pg "$SUB" "$PG16_IMAGE" on
  wait_ready "$SUB" || { docker logs "$SUB" 2>&1 | tail -20; return 1; }
  docker exec "$SUB" rm -f /tmp/relay.log
  docker exec -d "$SUB" python3 /probe/pg_hello_relay.py \
    --listen 127.0.0.1:6543 --upstream "$SERVER:5432" --log /tmp/relay.log
  sleep 1
}

# server_openssl_conf NAME: the OPENSSL_CONF of the server process (PID 1).
server_openssl_conf() {
  docker exec "$1" sh -c "tr '\\0' '\\n' < /proc/1/environ" | sed -n 's/^OPENSSL_CONF=//p'
}

relay_log() { docker exec "$SUB" cat /tmp/relay.log 2>/dev/null || true; }

# replicate PART: a publication on the publisher, a subscription on the
# subscriber through the relay, one row; 0 once the row is on the subscriber.
replicate() {
  local part="$1" i=0
  psql_on "$SERVER" -c "create table public.probe (id int primary key, v text); create publication probe_pub for table public.probe;"
  psql_on "$SUB" -c "create table public.probe (id int primary key, v text);"
  psql_on "$SUB" -c "create subscription probe_sub connection '$CONNINFO password=$PW' publication probe_pub;"
  psql_on "$SERVER" -c "insert into public.probe values (1, '$part');"
  while [ "$i" -lt 60 ]; do
    if [ "$(psql_on "$SUB" -c "select count(*) from public.probe where v = '$part'")" = "1" ]; then
      return 0
    fi
    sleep 1
    i=$((i + 1))
  done
  return 1
}

# check_lines PART WANT_GROUP WANT_RETRY: every relay line so far ended on
# WANT_GROUP, offered SecP256r1MLKEM768 first, and its retry is WANT_RETRY.
check_lines() {
  local part="$1" want="$2" retry="$3" log n bad
  log="$(relay_log)"
  echo "$log" | sed 's/^/        relay: /'
  n="$(echo "$log" | grep -c '^conn=' || true)"
  bad="$(echo "$log" | grep '^conn=' | grep -v -e " offered=SecP256r1MLKEM768," -e " offered=SecP256r1MLKEM768 " | grep -c . || true)"
  [ "$bad" = "0" ] && pass "$part: every connection ($n) offered SecP256r1MLKEM768 first" \
    || fail "$part: $bad of $n connections did not offer SecP256r1MLKEM768 first"
  bad="$(echo "$log" | grep '^conn=' | grep -v " retry=$retry group=$want tls=1.3" | grep -c . || true)"
  if [ "$n" -ge 2 ] && [ "$bad" = "0" ]; then
    pass "$part: every connection ($n) ended on $want over TLS 1.3, HelloRetryRequest: $retry"
  else
    fail "$part: of $n connections (two or more expected), $bad did not end on $want with HelloRetryRequest $retry"
  fi
}

# server_dblink PART: two connections from the subscriber's server process
# (dblink, the libpq the server loads) to the publisher through the relay.
server_dblink() {
  local part="$1" got
  psql_on "$SUB" -c "create extension if not exists dblink schema public" >/dev/null
  got="$(psql_on "$SUB" -c "select (select x from public.dblink('$CONNINFO password=$PW', 'select 1') as t(x int)) + (select x from public.dblink('$CONNINFO password=$PW', 'select 1') as t(x int))" 2>&1 || true)"
  [ "$got" = "2" ] && pass "$part: the subscriber's server reaches the publisher through the relay with sslmode=verify-full (dblink, twice)" \
    || fail "$part: dblink from the subscriber's server: $got"
}

stop_pair() { docker rm -f "$SERVER" "$SUB" >/dev/null 2>&1 || true; }

for image in "$PG16_IMAGE" "$PG18_IMAGE"; do
  info "image $image: $(docker run --rm --entrypoint /bin/bash "$image" -c 'postgres --version; openssl version 2>/dev/null || rpm -q openssl-libs' | tr '\n' ' ')"
done

# --- S: the switch in the entrypoint ------------------------------------------
echo "== S: GOAT_PG_TLS and OPENSSL_CONF in the postgres-spock entrypoint"
for sw in on off on-nofile; do
  start_pg "$SERVER" "$PG16_IMAGE" "$sw"
  if [ "$sw" = on-nofile ]; then
    if wait_ready "$SERVER"; then
      fail "S: GOAT_PG_TLS=on without the file: the server started"
    else
      code="$(docker inspect -f '{{.State.ExitCode}}' "$SERVER" 2>/dev/null || true)"
      said="$(docker logs "$SERVER" 2>&1 | grep -m1 'goat-pg-local-ident: GOAT_PG_TLS=on and no readable' || true)"
      [ "$code" = "66" ] && [ -n "$said" ] && pass "S: GOAT_PG_TLS=on without the file: the server refuses to start (exit 66) and names the file" \
        || fail "S: GOAT_PG_TLS=on without the file: exit '$code', message '$said'"
    fi
    docker rm -f "$SERVER" >/dev/null 2>&1 || true
    continue
  fi
  if wait_ready "$SERVER"; then
    got="$(server_openssl_conf "$SERVER")"
    case "$sw" in
      on) [ "$got" = "$PQ_CONF" ] && pass "S: GOAT_PG_TLS=on: the server runs with OPENSSL_CONF=$got" \
            || fail "S: GOAT_PG_TLS=on: the server's OPENSSL_CONF is '$got'" ;;
      off) [ -z "$got" ] && pass "S: GOAT_PG_TLS unset: the server runs with no OPENSSL_CONF" \
            || fail "S: GOAT_PG_TLS unset: the server's OPENSSL_CONF is '$got'" ;;
    esac
  else
    fail "S: GOAT_PG_TLS=$sw: the server did not start"
    docker logs "$SERVER" 2>&1 | tail -20
  fi
  docker rm -f "$SERVER" >/dev/null 2>&1 || true
done

# --- A: Postgres 16 publisher -------------------------------------------------
echo "== A: publisher on Postgres 16 ($PG16_IMAGE), subscriber Postgres 16, the switch on for both"
start_pg "$SERVER" "$PG16_IMAGE" on
if wait_ready "$SERVER" && start_subscriber; then
  info "A: publisher ssl_ecdh_curve=$(psql_on "$SERVER" -c 'show ssl_ecdh_curve')"
  psql_on "$SUB" -c "select 1" >/dev/null
  # postgres-spock refuses pgoutput, so no subscription here: the subscriber's
  # server opens the connections itself, through dblink, with the OPENSSL_CONF
  # its entrypoint set.
  server_dblink A
  check_lines A secp256r1 secp256r1
else
  fail "A: the Postgres 16 publisher or subscriber did not start"
  docker logs "$SERVER" 2>&1 | tail -20
fi
stop_pair

# --- B: Postgres 16 cannot be given the hybrid group --------------------------
echo "== B: Postgres 16 with ssl_ecdh_curve=SecP256r1MLKEM768"
start_pg "$SERVER" "$PG16_IMAGE" on -c ssl_ecdh_curve=SecP256r1MLKEM768
if wait_ready "$SERVER"; then
  fail "B: Postgres 16 started with ssl_ecdh_curve=SecP256r1MLKEM768"
else
  why="$(docker logs "$SERVER" 2>&1 | grep -m1 'ECDH: unrecognized curve name' || true)"
  [ -n "$why" ] && pass "B: Postgres 16 refuses to start: ${why#*FATAL:  }" \
    || { fail "B: Postgres 16 did not start, for another reason"; docker logs "$SERVER" 2>&1 | tail -20; }
fi
stop_pair

# --- C, D, E: Postgres 18 publisher -------------------------------------------
echo "== C: publisher on Postgres 18 ($PG18_IMAGE) with ssl_groups, subscriber Postgres 16 with the switch on"
start_pg "$SERVER" "$PG18_IMAGE" off -c ssl_groups=SecP256r1MLKEM768:prime256v1:secp384r1
if wait_ready "$SERVER" && start_subscriber; then
  info "C: publisher ssl_groups=$(psql_on "$SERVER" -c 'show ssl_groups')"
  server_dblink C
  replicate C && pass "C: a row replicates from the Postgres 18 publisher to the Postgres 16 subscriber" \
    || fail "C: the row did not replicate"
  check_lines C SecP256r1MLKEM768 -
  info "C: publisher pg_stat_ssl for the relay's connections: $(psql_on "$SERVER" -c "select string_agg(distinct version || ' ' || cipher, ', ') from pg_stat_ssl s join pg_stat_activity a using (pid) where a.client_addr is not null and s.ssl")"

  echo "== D: the switch off, against the Postgres 18 publisher"
  docker exec "$SUB" rm -f /tmp/relay.log
  docker exec -e PGPASSWORD="$PW" "$SUB" psql "$CONNINFO" -Atqc 'select 1' >/dev/null || true
  sleep 1
  off_line="$(relay_log | tail -1)"
  echo "        relay: $off_line"
  offered_off="$(echo "$off_line" | sed -n 's/.* offered=\([^ ]*\) .*/\1/p')"
  case "$offered_off" in
    X25519,*) pass "D: the image's crypto policy offers X25519 first, without the switch" ;;
    *) fail "D: without the switch the client offers '$offered_off'" ;;
  esac
  echo "$off_line" | grep -q " retry=secp256r1 group=secp256r1 tls=1.3" \
    && pass "D: without the switch the client ends on secp256r1 after a HelloRetryRequest" \
    || fail "D: without the switch: $off_line"

  echo "== E: a client offering only X25519MLKEM768, against the Postgres 18 publisher"
  if docker exec -e PGPASSWORD="$PW" -e OPENSSL_CONF=/probe/x25519mlkem768-only.cnf "$SUB" \
      psql "$CONNINFO" -Atqc 'select 1' >/dev/null 2>"$WORK/e.err"; then
    fail "E: an X25519MLKEM768-only client was accepted"
  else
    sleep 1
    e_line="$(relay_log | tail -1)"
    echo "        relay: $e_line"
    echo "$e_line" | grep -q " offered=X25519MLKEM768 .* group=- " \
      && pass "E: an X25519MLKEM768-only client is refused: $(grep -m1 -o 'SSL error: .*\|alert .*' "$WORK/e.err" || head -1 "$WORK/e.err")" \
      || fail "E: the refusal was not at the handshake: $e_line"
  fi
else
  fail "C: the Postgres 18 publisher or subscriber did not start"
  docker logs "$SERVER" 2>&1 | tail -20
fi
stop_pair

if [ "$FAILS" -gt 0 ]; then
  echo "probe.sh: $FAILS check(s) failed"
  exit 1
fi
echo "probe.sh: every check passed"
