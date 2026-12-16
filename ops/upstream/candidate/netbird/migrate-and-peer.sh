#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
#
# migrate-and-peer.sh: NetBird candidate row (ADR 1262, upstream-upgrade-process.md §4;
# ADR 1324 decision 9). Management's schema migrates forward on a copy, and peers at
# mixed versions connect through management, signal and relay.
#
# On a throwaway network: PostgreSQL (the fleet postgres-spock image), a signal server
# and a relay. The current management image starts on an empty database and creates its
# schema, or, with a dump directory (netbird.sql, from pg_dump of a site), on a restored
# copy of a site's database. The row then makes what a standup makes:
#   - an account and its All group with mgmt-host-bootstrap create-account (with a dump,
#     the account CANDIDATE_ACCOUNT_ID that is already there);
#   - the bootstrap admin service user and its token, offline, with the image's own
#     `service-user bootstrap-user` and `bootstrap-token-install` (ADR 1274);
#   - an accept policy All to All through the REST API with that token (no account
#     carries one by default, ADR 1185);
#   - a setup key with mgmt-host-bootstrap create-setup-key.
# An old and a new client enrol and must reach each other: each lists the other as
# connected, and each pings the other's NetBird address. Then the candidate management
# image starts on the same database, which migrates the schema forward, and:
#   - both clients reconnect and reach each other again (old client, new management);
#   - mgmt-host-bootstrap mints a setup key on the migrated schema, a third client (new)
#     enrols with it and reaches the old one;
#   - the bootstrap token still answers the REST API.
# Every check runs on the current image first, so a failure after the migration is the
# candidate's. With RELAY_FORCE=1 (the default) the clients run with NB_FORCE_RELAY, so
# every connection goes through the relay. Needs docker, python3 with PyYAML, and go (or
# the golang image ops/netbird/Dockerfile names, to build mgmt-host-bootstrap).
#
#   migrate-and-peer.sh <mgmt-now> <mgmt-candidate> <client-old> <client-new> [dump-dir]
# Both management images are netbird-mgmt builds (ops/netbird/Dockerfile): the current
# one is the fleet pin (ops/pins/fleet-pins.yaml), the candidate the build of the release
# under test. The clients are netbirdio/netbird images. Optional environment:
#   PG_IMAGE, SIGNAL_IMAGE, RELAY_IMAGE   images (defaults below)
#   NB_PGPORT                            loopback port for PostgreSQL (default 15432)
#   NB_MPORT                             loopback port for the management API (default 15480)
#   RELAY_FORCE                          1: every client forces the relay; 0: any path
#   CANDIDATE_ACCOUNT_ID, CANDIDATE_ENCRYPTION_KEY   with a dump: the account in it and
#                                        the site's DataStoreEncryptionKey
set -uo pipefail

MNOW="${1:?usage: migrate-and-peer.sh <mgmt-now> <mgmt-candidate> <client-old> <client-new> [dump-dir]}"
MCAND="${2:?management candidate image}"; COLD="${3:?old client image}"; CNEW="${4:?new client image}"
DUMP="${5:-}"
DOCKER="${DOCKER:-docker}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/../../../.." && pwd)"
GHCR_ORG="${GHCR_ORG:-usareur-af}"
pin() {  # pin <fleet-pins component>
  python3 -c 'import sys, yaml
c = yaml.safe_load(open(sys.argv[1]))["components"][sys.argv[2]]["fleet"]
print(c.replace("{{ ghcr_org }}", sys.argv[3]))' "$REPO/ops/pins/fleet-pins.yaml" "$1" "$GHCR_ORG"
}
fact() {  # fact <netbird.yaml fact>
  python3 -c 'import sys, yaml; print(yaml.safe_load(open(sys.argv[1]))["facts"][sys.argv[2]])' \
    "$REPO/ops/upstream/deps/netbird.yaml" "$1"
}
PG_IMAGE="${PG_IMAGE:-$(pin postgres-spock)}"
SIGNAL_IMAGE="${SIGNAL_IMAGE:-netbirdio/signal:0.79.0@sha256:04c401eb167ef1aaaf266f9b5a4ee54bdac9d1d650db3a3e1288601632fa6d41}"
RELAY_IMAGE="${RELAY_IMAGE:-$(fact stock_relay_image)}"
NB_PGPORT="${NB_PGPORT:-15432}"; NB_MPORT="${NB_MPORT:-15480}"
RELAY_FORCE="${RELAY_FORCE:-1}"
TAG="nb-cand-$$"
NET="$TAG-net"
SU_NAME="svc-candidate-row"
SU_DIR="/run/goat-bootstrap"
umask 077   # the encryption key, setup keys and token outputs are the runner's alone
WORK="$(mktemp -d)"
FAILS=0
PEERS=()

cleanup() {
  $DOCKER rm -f "$TAG-pg" "$TAG-signal" "$TAG-relay" "$TAG-mgmt" "${PEERS[@]}" >/dev/null 2>&1 || true
  $DOCKER network rm "$NET" >/dev/null 2>&1 || true
  rm -rf "$WORK"
}
trap cleanup EXIT

say() { echo "$*"; }
fail() { echo "  FAIL $*"; FAILS=$((FAILS + 1)); }
die() { echo "[ERROR] $*"; exit 1; }
rnd() { head -c "$1" /dev/urandom | base64 | tr -d '/+=\n'; }

PG_PASS="$(rnd 18)"
RELAY_SECRET="$(rnd 24)"
if [ -n "$DUMP" ]; then
  ENC_KEY="${CANDIDATE_ENCRYPTION_KEY:?with a dump, give the site DataStoreEncryptionKey}"
  : "${CANDIDATE_ACCOUNT_ID:?with a dump, name the account}"
else
  ENC_KEY="$(head -c 32 /dev/urandom | base64)"
fi
DSN_HOST="host=127.0.0.1 port=$NB_PGPORT user=postgres password=$PG_PASS dbname=netbird sslmode=disable client_encoding=UTF8"

say "== NetBird candidate: management $MNOW -> $MCAND; clients $COLD and $CNEW${DUMP:+; from $DUMP}"
say "   postgres $PG_IMAGE, signal $SIGNAL_IMAGE, relay $RELAY_IMAGE, relay forced: $RELAY_FORCE"

# mgmt-host-bootstrap, the tool a standup runs, from this tree.
if command -v go >/dev/null 2>&1; then
  (cd "$REPO/ops/mgmt-host-bootstrap" && go build -o "$WORK/mhb" .) || die "building mgmt-host-bootstrap"
else
  GO_IMAGE="$(sed -nE 's/^FROM (golang:[^ ]+) AS source$/\1/p' "$REPO/ops/netbird/Dockerfile")"
  $DOCKER run --rm -u "$(id -u):$(id -g)" -e HOME=/tmp -e GOCACHE=/tmp/gocache -e GOPATH=/tmp/gopath \
    -v "$REPO/ops/mgmt-host-bootstrap:/src:ro" -v "$WORK:/out" -w /src "$GO_IMAGE" \
    go build -buildvcs=false -o /out/mhb . || die "building mgmt-host-bootstrap in $GO_IMAGE"
fi
mhb() { "$WORK/mhb" --dsn "$DSN_HOST" "$@"; }

$DOCKER network create "$NET" >/dev/null || die "creating the network"
$DOCKER run -d --name "$TAG-pg" --network "$NET" -p "127.0.0.1:$NB_PGPORT:5432" -e POSTGRES_PASSWORD="$PG_PASS" \
  "$PG_IMAGE" postgres -c config_file=/etc/postgresql/postgresql.conf -c hba_file=/etc/postgresql/pg_hba.conf >/dev/null \
  || die "starting postgres"
psqlc() { $DOCKER exec -i -e PGPASSWORD="$PG_PASS" "$TAG-pg" psql -h 127.0.0.1 -U postgres -v ON_ERROR_STOP=1 "$@"; }
# The image's first server, during init, listens on its socket only and then restarts;
# ready over TCP means the server that stays.
for _ in $(seq 1 90); do psqlc -d netbird -tAc 'select 1' >/dev/null 2>&1 && break; sleep 2; done
psqlc -d netbird -tAc 'select 1' >/dev/null 2>&1 || { $DOCKER logs "$TAG-pg" 2>&1 | tail -10; die "postgres did not come up"; }
if [ -n "$DUMP" ]; then
  psqlc -q -d netbird < "$DUMP/netbird.sql" >/dev/null || die "restoring $DUMP/netbird.sql"
fi

$DOCKER run -d --name "$TAG-signal" --network "$NET" --network-alias signal "$SIGNAL_IMAGE" \
  run --port 10000 --log-file console >/dev/null || die "starting signal"
$DOCKER run -d --name "$TAG-relay" --network "$NET" --network-alias relay \
  -e NB_LISTEN_ADDRESS=:33080 -e NB_EXPOSED_ADDRESS=rel://relay:33080 -e NB_AUTH_SECRET="$RELAY_SECRET" \
  "$RELAY_IMAGE" >/dev/null || die "starting the relay"

cat > "$WORK/management.json" <<EOF
{
  "Stuns": [],
  "TURNConfig": {"Turns": [], "CredentialsTTL": "12h", "Secret": "none", "TimeBasedCredentials": false},
  "Relay": {"Addresses": ["rel://relay:33080"], "CredentialsTTL": "24h", "Secret": "$RELAY_SECRET"},
  "Signal": {"Proto": "http", "URI": "signal:10000"},
  "Datadir": "/var/lib/netbird",
  "DataStoreEncryptionKey": "$ENC_KEY",
  "HttpConfig": {"Address": "0.0.0.0:80", "AuthAudience": "netbird", "AuthIssuer": "https://auth.example.invalid/",
                 "AuthKeysLocation": "http://127.0.0.1:1/jwks.json", "AuthUserIDClaim": "sub"},
  "IdpManagerConfig": {"ManagerType": "none"},
  "ReverseZone": "in-addr.arpa.",
  "StoreConfig": {"Engine": "postgres"}
}
EOF
# The management image runs as a non-root user and reads this file through its own bind
# mount, so the file is readable and $WORK stays 0700: no other local account reaches it.
chmod 644 "$WORK/management.json"

start_mgmt() {  # start_mgmt <image>: migrations on, as the one migrating node of an upgrade
  $DOCKER rm -f "$TAG-mgmt" >/dev/null 2>&1 || true
  $DOCKER run -d --name "$TAG-mgmt" --network "$NET" --network-alias mgmt -p "127.0.0.1:$NB_MPORT:80" \
    -e NETBIRD_STORE_ENGINE_POSTGRES_DSN="host=$TAG-pg user=postgres password=$PG_PASS dbname=netbird sslmode=disable client_encoding=UTF8" \
    -e NETBIRD_RUN_MIGRATIONS=true -e NB_DISABLE_GEOLOCATION=true \
    --tmpfs "$SU_DIR:rw,mode=0700" \
    -v "$WORK/management.json:/etc/netbird/management.json:ro" "$1" management --log-file console >/dev/null || return 1
  local code
  for _ in $(seq 1 120); do
    code="$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$NB_MPORT/api/peers" 2>/dev/null)"
    case "$code" in 401|403|404) return 0 ;; esac
    $DOCKER inspect -f '{{.State.Running}}' "$TAG-mgmt" 2>/dev/null | grep -q true || break
    sleep 2
  done
  $DOCKER logs "$TAG-mgmt" 2>&1 | tail -25
  return 1
}

api() {  # api <method> <path> [json body]: prints the body; fails on a status outside 2xx
  python3 - "$NB_MPORT" "$TOKEN" "$@" <<'PY'
import json, sys, urllib.request, urllib.error
port, token, method, path = sys.argv[1:5]
body = sys.argv[5].encode() if len(sys.argv) > 5 else None
req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=body, method=method,
                             headers={"Authorization": f"Token {token}", "Content-Type": "application/json"})
try:
    with urllib.request.urlopen(req, timeout=20) as r:
        print(r.read().decode())
except urllib.error.HTTPError as e:
    print(f"{method} {path}: {e.code} {e.read().decode()[:400]}", file=sys.stderr)
    sys.exit(1)
PY
}

setup_key() {  # setup_key <label>: a reusable key, written to $WORK/key-<label>.env
  mhb create-setup-key --account "$ACCOUNT" --role peer --ttl 1h --usage 10 --name "candidate-row-$1" \
    > "$WORK/key-$1.out" 2>&1 || { cat "$WORK/key-$1.out"; return 1; }
  sed -nE 's/^plaintext: *([^ ]+)$/NB_SETUP_KEY=\1/p' "$WORK/key-$1.out" > "$WORK/key-$1.env"
  chmod 600 "$WORK/key-$1.env"
  [ -s "$WORK/key-$1.env" ]
}

start_peer() {  # start_peer <name> <image> <key label>
  local c="$TAG-$1" relay=()
  [ "$RELAY_FORCE" = 1 ] && relay=(-e NB_FORCE_RELAY=true)
  PEERS+=("$c")
  $DOCKER run -d --name "$c" --network "$NET" --cap-add NET_ADMIN --cap-add SYS_ADMIN --device /dev/net/tun \
    --env-file "$WORK/key-$3.env" -e NB_MANAGEMENT_URL=http://mgmt:80 -e NB_HOSTNAME="$1" "${relay[@]}" \
    "$2" >/dev/null
}

peer_state() {  # peer_state <name> <other>: "<own ip> <other's status> <connection type>"
  $DOCKER exec "$TAG-$1" netbird status --json 2>/dev/null | python3 -c '
import json, sys
other = sys.argv[1]
try:
    s = json.load(sys.stdin)
except ValueError:
    print("- - -"); sys.exit(0)
own = (s.get("netbirdIp") or "-").split("/")[0]
for p in (s.get("peers") or {}).get("details") or []:
    if (p.get("fqdn") or "").split(".")[0] == other:
        print(own, p.get("status") or "-", (p.get("connectionType") or "-").replace(" ", "_"),
              (p.get("netbirdIp") or "-").split("/")[0])
        break
else:
    print(own, "absent", "-", "-")' "$2"
}

reach() {  # reach <a> <b> <label>: a lists b connected and pings it
  local st=()
  for _ in $(seq 1 60); do
    read -r -a st < <(peer_state "$1" "$2")
    [ "${st[1]:-}" = Connected ] && break
    sleep 3
  done
  if [ "${st[1]:-}" != Connected ]; then
    fail "$3: $1 does not list $2 as connected (status ${st[1]:-none})"
    $DOCKER exec "$TAG-$1" netbird status -d 2>&1 | tail -15
    return
  fi
  if [ "$RELAY_FORCE" = 1 ] && [ "${st[2]}" != Relayed ]; then
    fail "$3: $1 reaches $2 over ${st[2]}, not through the relay"; return
  fi
  if $DOCKER exec "$TAG-$1" ping -c 3 -W 3 "${st[3]}" >/dev/null 2>&1; then
    say "  PASS $3: $1 reaches $2 (${st[2]}, ${st[3]})"
  else
    fail "$3: $1 lists $2 as connected but does not ping ${st[3]}"
  fi
}

# --- the current image ------------------------------------------------------------
start_mgmt "$MNOW" || die "$MNOW does not start"
say "  PASS current management $MNOW starts${DUMP:+ on the restored copy}"
if [ -n "$DUMP" ]; then
  ACCOUNT="$CANDIDATE_ACCOUNT_ID"
else
  mhb create-account --owner candidate@example.invalid --site-name candidate > "$WORK/account.out" 2>&1 \
    || { cat "$WORK/account.out"; die "create-account"; }
  ACCOUNT="$(sed -nE 's/^account_id: *([^ ]+)$/\1/p' "$WORK/account.out")"
  [ -n "$ACCOUNT" ] || { cat "$WORK/account.out"; die "create-account printed no account id"; }
  # Management reads the account at start; restart it so it serves the new one.
  start_mgmt "$MNOW" || die "$MNOW does not restart"
fi

svcuser() { $DOCKER exec -i "$TAG-mgmt" netbird-mgmt service-user "$1" --config /etc/netbird/management.json \
         --name "$SU_NAME" --dir "$SU_DIR" ${ACCOUNT:+--account-id "$ACCOUNT"}; }
svcuser bootstrap-user > "$WORK/su.out" 2>&1 </dev/null || { cat "$WORK/su.out"; die "service-user bootstrap-user"; }
TOKEN="$($DOCKER exec "$TAG-mgmt" sh -c "cat $SU_DIR/$SU_NAME.token")"
[ -n "$TOKEN" ] || die "no pending token in $SU_DIR"
printf '%s\n' "$TOKEN" | svcuser bootstrap-token-install > "$WORK/su.out" 2>&1 || { cat "$WORK/su.out"; die "service-user bootstrap-token-install"; }
api GET /api/users >/dev/null || die "the bootstrap token does not answer the REST API on $MNOW"
say "  PASS current management: the bootstrap token is minted offline and answers the REST API"

ALL="$(api GET /api/groups | python3 -c 'import json,sys; print(next(g["id"] for g in json.load(sys.stdin) if g["name"] == "All"))')" \
  || die "no All group"
api POST /api/policies "{\"name\":\"candidate-row\",\"enabled\":true,\"rules\":[{\"name\":\"all\",\"enabled\":true,\"action\":\"accept\",\"bidirectional\":true,\"protocol\":\"all\",\"sources\":[\"$ALL\"],\"destinations\":[\"$ALL\"]}]}" \
  >/dev/null || die "creating the policy"

setup_key now || die "create-setup-key on the current schema"
start_peer old "$COLD" now || die "starting the old client"
start_peer new "$CNEW" now || die "starting the new client"
reach old new "current management"
reach new old "current management"
[ "$FAILS" -eq 0 ] || die "the current images fail the checks; the row proves nothing about the candidate"

# --- the candidate ----------------------------------------------------------------
$DOCKER rm -f "$TAG-mgmt" >/dev/null
if start_mgmt "$MCAND"; then say "  PASS the schema migrates forward and $MCAND starts on it"
else echo "[FAIL] $MCAND does not migrate the schema or does not start on it"; exit 1; fi
if api GET /api/users >/dev/null; then say "  PASS candidate management: the bootstrap token still answers the REST API"
else fail "candidate management: the bootstrap token no longer answers"; fi
reach old new "candidate management"
reach new old "candidate management"
if setup_key cand; then
  say "  PASS mgmt-host-bootstrap mints a setup key on the migrated schema"
  start_peer late "$CNEW" cand || die "starting the third client"
  reach late old "candidate management, enrolled after the migration"
  reach old late "candidate management, enrolled after the migration"
  # Each client that predates the migration learns of a peer that exists only on the
  # candidate, so each has synced with it, not only kept its old tunnels.
  reach late new "candidate management, enrolled after the migration"
  reach new late "candidate management, enrolled after the migration"
else
  fail "mgmt-host-bootstrap create-setup-key on the migrated schema"
fi

if [ "$FAILS" -ne 0 ]; then echo "[FAIL] $FAILS check(s) failed"; exit 1; fi
echo "[PASS] the schema migrates forward and peers at mixed versions connect on the candidate"
