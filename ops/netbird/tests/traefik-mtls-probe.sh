#!/usr/bin/env bash
# traefik-mtls-probe.sh: NetBird peers reach management through Traefik, and
# Traefik reaches management over mutual TLS with SPIFFE certificates (row 7 of
# docs/design/validated-encryption-every-hop.md; ADR 1302 decisions 2 and 10,
# ADR 1305 decision 1).
#
# It starts Postgres, a SPIRE server and agent, management from the image under
# test with its listener on SPIFFE certificates and GOAT_TLS_CLIENT_CA_FILE and
# GOAT_TLS_CLIENT_SPIFFE_IDS set to Traefik's ID, a signal server, Traefik with
# a SPIFFE serversTransport to management, and NetBird peers that enroll with
# a setup key through Traefik's TLS entrypoint. Between Traefik and management,
# hoptap (ops/ansible/roles/oauth2-proxy-surface/tests/upstream-mtls-e2e/hoptap)
# relays the hop unchanged and reports each handshake it carried. Traefik takes
# its SVID from the agent's Workload API (spiffe://<td>/traefik, selector
# unix:uid:0); management reads SVID files, as a spiffe-helper writes them.
#
# Parts:
#   listener  management logs its client-certificate rule; direct to it, a
#             handshake with no client certificate, with another SVID, or at
#             TLS 1.2 is refused, and Traefik's SVID reaches the REST API
#   hop       Traefik's handshakes to management: TLS 1.3, the group they end
#             on, and whether management asked for another key share
#   peers     two peers enroll through Traefik, report management connected,
#             and management lists each as connected: the Login call and the
#             Sync stream work over the hop (the account has no policy, so
#             peers do not list each other)
#   stream    after HOLD seconds (default 150) both peers still hold their Sync
#             streams by their own status and by management's, and a third
#             peer enrolls over the same hop
#   control   Traefik dialing management without a client certificate gets no
#             answer from it (HTTP 502)
#
# Usage: bash ops/netbird/tests/traefik-mtls-probe.sh MGMT_IMAGE TRAEFIK_IMAGE SPIRE_SERVER_IMAGE SPIRE_AGENT_IMAGE
#        bash ops/netbird/tests/traefik-mtls-probe.sh --peer-log-check CONTAINER...
#          runs only the stream part's disconnect check on the named containers'
#          logs (tests/netbird-mtls-probe-disconnect.bats drives it).
#        bash ops/netbird/tests/traefik-mtls-probe.sh --mgmt-log-check CONTAINER
#          runs only the management log check on the named container's log
#          (tests/netbird-mtls-probe-disconnect.bats drives it).
# Needs: docker with /dev/net/tun (the peers), openssl 3, curl. Bash 3.2.
# Exit 0 when every part passes, 1 on a failed part, 2 on bad arguments.
set -euo pipefail

FAILS=0
pass() { printf 'PASS  %s\n' "$*"; }
fail() { printf 'FAIL  %s\n' "$*"; FAILS=$((FAILS + 1)); }

# The Sync stream's loss and the Job stream's (which the client retries
# without marking management disconnected) both fail the hold. The log is read
# whole before grep: grep -m1 on a pipe stops early, docker logs then dies of
# SIGPIPE and, under pipefail, a logged disconnect would read as none.
DISCONNECT='disconnected from (the )?management|management.*(connection|stream).*(lost|closed|error)|job stream disconnected|failed to open job stream'
check_peer_log() { # <label> <container>
    if ! log="$(docker logs "$2" 2>&1)"; then
        fail "stream: peer $1's log could not be read: $(printf '%s\n' "$log" | head -1)"
    elif line="$(grep -i -m1 -E "$DISCONNECT" <<<"$log")"; then
        fail "stream: peer $1 logged a management disconnect: $line"
    else
        pass "stream: peer $1 logged no management or Job stream disconnect"
    fi
}

# Management's log, read whole and its read checked, as the peers' are: a
# failed docker logs fails the part instead of reading as a clean log.
check_mgmt_log() { # <container>
    if ! log="$(docker logs "$1" 2>&1)"; then
        fail "management log could not be read: $(printf '%s\n' "$log" | head -1)"
    elif hits="$(grep -E -i -m3 'panic|not allowed in FIPS' <<<"$log")"; then
        fail "management log names a FIPS refusal or a panic: ${hits//$'\n'/ }"
    else
        pass "management log has no FIPS refusal and no panic"
    fi
}

if [ "${1:-}" = --peer-log-check ]; then
    shift
    [ "$#" -gt 0 ] || { echo "usage: bash ops/netbird/tests/traefik-mtls-probe.sh --peer-log-check CONTAINER..." >&2; exit 2; }
    for c in "$@"; do check_peer_log "$c" "$c"; done
    [ "$FAILS" -eq 0 ] || exit 1
    exit 0
fi
if [ "${1:-}" = --mgmt-log-check ]; then
    [ "$#" -eq 2 ] || { echo "usage: bash ops/netbird/tests/traefik-mtls-probe.sh --mgmt-log-check CONTAINER" >&2; exit 2; }
    check_mgmt_log "$2"
    [ "$FAILS" -eq 0 ] || exit 1
    exit 0
fi

usage() { echo "usage: bash ops/netbird/tests/traefik-mtls-probe.sh MGMT_IMAGE TRAEFIK_IMAGE SPIRE_SERVER_IMAGE SPIRE_AGENT_IMAGE" >&2; exit 2; }
[ "$#" -eq 4 ] || usage
MGMT_IMAGE="$1"; TRAEFIK_IMAGE="$2"; SERVER_IMAGE="$3"; AGENT_IMAGE="$4"

HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../../.." && pwd)"
PG_IMAGE="${PG_IMAGE:-postgres:16.4@sha256:e62fbf9d3e2b49816a32c400ed2dba83e3b361e6833e624024309c35d334b412}"
SIGNAL_IMAGE="${SIGNAL_IMAGE:-netbirdio/signal:0.79.0@sha256:04c401eb167ef1aaaf266f9b5a4ee54bdac9d1d650db3a3e1288601632fa6d41}"
PEER_IMAGE="${PEER_IMAGE:-netbirdio/netbird:0.71.4@sha256:c4195811bf9999544db5176950a0d6513c880d0195450b59eb156c254e0dd3b5}"
GO_IMAGE="${GO_IMAGE:-$(sed -n 's/^FROM \(golang:[^ ]*\) AS source$/\1/p' "$HERE/../Dockerfile")}"
[ -n "$GO_IMAGE" ] || { echo "FATAL no source-stage Go image in ops/netbird/Dockerfile" >&2; exit 2; }
HOPTAP_SRC="$REPO/ops/ansible/roles/oauth2-proxy-surface/tests/upstream-mtls-e2e/hoptap"
HOLD="${HOLD:-150}"
MODULE="v1.0.0-c2097c7c"

TD="zagros.example"
NAME="mgmt.zagros.example"
TRAEFIK_ID="spiffe://$TD/traefik"
MGMT_ID="spiffe://$TD/management-a"
OTHER_ID="spiffe://$TD/onboard-runner"
SERVER_SOCK="/tmp/spire-server/private/api.sock"
AGENT_SOCK_DIR="/run/spire/sockets"

TAG="nb-traefik-mtls-$$"
WORK="$(mktemp -d)"
NET="$TAG"
PROBE="traefik-mtls-probe"
PEERS=""

die() { printf 'FAIL  setup: %s\n' "$*"; FAILS=$((FAILS + 1)); exit 1; }

cleanup() {
    rc=$?
    if [ "$rc" -ne 0 ] || [ "$FAILS" -ne 0 ]; then
        for c in mgmt traefik hoptap signal $PEERS; do
            docker inspect "$TAG-$c" >/dev/null 2>&1 || continue
            echo "--- last log lines: $c"
            docker logs --tail 30 "$TAG-$c" 2>&1 | grep -v -i -E 'password|secret|setup.?key|token' || true
        done
    fi
    for c in $PEERS traefik traefik-plain hoptap signal mgmt agent server pg; do
        docker rm -f "$TAG-$c" >/dev/null 2>&1 || true
    done
    docker image rm "$TAG-bootstrap" >/dev/null 2>&1 || true
    docker network rm "$NET" >/dev/null 2>&1 || true
    docker run --rm -v "$WORK:/w" --entrypoint sh "$PG_IMAGE" -c 'rm -rf /w/*' >/dev/null 2>&1 || true
    rm -rf "$WORK"
    if [ "$FAILS" -eq 0 ] && [ "$rc" -eq 0 ]; then
        echo "$PROBE: every part passed"
    elif [ "$FAILS" -eq 0 ]; then
        echo "$PROBE: setup failed (exit $rc) before any part ran"
    else
        echo "$PROBE: $FAILS part(s) failed"
        [ "$rc" -eq 2 ] || rc=1
    fi
    exit "$rc"
}
trap cleanup EXIT

srv() { docker exec "$TAG-server" /opt/spire/bin/spire-server "$@" -socketPath "$SERVER_SOCK"; }
wait_for() { # <seconds> <command...>
    n="$1"; shift; i=0
    until "$@" >/dev/null 2>&1; do i=$((i + 1)); [ "$i" -lt "$n" ] || return 1; sleep 1; done
}

# --- configuration ----------------------------------------------------------
mkdir -p "$WORK/server" "$WORK/agent" "$WORK/sock" "$WORK/svid-mgmt" "$WORK/svid-traefik" \
    "$WORK/svid-other" "$WORK/traefik" "$WORK/front" "$WORK/mgmt" "$WORK/marker" "$WORK/bin"
cat > "$WORK/server/server.conf" <<EOF
server {
  bind_address = "0.0.0.0"
  bind_port    = "8081"
  socket_path  = "$SERVER_SOCK"
  trust_domain = "$TD"
  data_dir     = "/opt/spire/data/server"
  log_level    = "INFO"
  ca_key_type  = "ec-p256"
}
plugins {
  DataStore "sql" {
    plugin_data {
      database_type     = "postgres"
      connection_string = "dbname=spire user=postgres password=\${SPIRE_DB_PASSWORD} host=pg port=5432 sslmode=disable"
    }
  }
  KeyManager "disk" {
    plugin_data { keys_path = "/opt/spire/data/server/keys.json" }
  }
  NodeAttestor "join_token" {
    plugin_data {}
  }
}
EOF
cat > "$WORK/agent/agent.conf" <<EOF
agent {
  data_dir          = "/opt/spire/data/agent"
  log_level         = "INFO"
  server_address    = "spire-server"
  server_port       = "8081"
  socket_path       = "$AGENT_SOCK_DIR/agent.sock"
  trust_bundle_path = "/run/spire/config/bundle.pem"
  trust_domain      = "$TD"
}
plugins {
  NodeAttestor "join_token" {
    plugin_data {}
  }
  KeyManager "memory" {
    plugin_data {}
  }
  WorkloadAttestor "unix" {
    plugin_data {}
  }
}
EOF

# The front door's certificate for the peers: a probe CA and a leaf for NAME.
openssl ecparam -name prime256v1 -genkey -noout -out "$WORK/front/ca.key" 2>/dev/null
openssl req -x509 -new -key "$WORK/front/ca.key" -subj /CN=probe-front-ca -days 1 -out "$WORK/front/ca.pem" 2>/dev/null
openssl ecparam -name prime256v1 -genkey -noout -out "$WORK/front/front.key" 2>/dev/null
openssl req -new -key "$WORK/front/front.key" -subj "/CN=$NAME" -out "$WORK/front/front.csr" 2>/dev/null
printf 'subjectAltName=DNS:%s\n' "$NAME" > "$WORK/front/ext"
openssl x509 -req -in "$WORK/front/front.csr" -CA "$WORK/front/ca.pem" -CAkey "$WORK/front/ca.key" \
    -CAcreateserial -days 1 -extfile "$WORK/front/ext" -out "$WORK/front/front.pem" 2>/dev/null

# Traefik with management as its service: the peers' gRPC, the REST API and
# the IdP all go to one backend, over the SPIFFE serversTransport. The plain
# router, on its own entrypoint, is the control: https to management with no
# client certificate.
cat > "$WORK/traefik/dynamic.yml" <<EOF
tls:
  certificates:
    - certFile: /front/front.pem
      keyFile: /front/front.key
  options:
    default:
      minVersion: VersionTLS13
http:
  routers:
    management:
      entryPoints: [websecure]
      rule: "Host(\`$NAME\`)"
      service: management-a
      tls: {}
    management-plain:
      entryPoints: [plain]
      rule: "PathPrefix(\`/\`)"
      service: management-plain
  services:
    management-a:
      loadBalancer:
        servers:
          - url: "https://management-a:443"
        serversTransport: spiffe-management-a
    management-plain:
      loadBalancer:
        servers:
          - url: "https://management-a:443"
        serversTransport: no-client-cert
  serversTransports:
    spiffe-management-a:
      spiffe:
        ids:
          - "$MGMT_ID"
    no-client-cert:
      insecureSkipVerify: true
EOF

POSTGRES_PASSWORD="$(openssl rand -hex 16)"
SPIRE_DB_PASSWORD="$POSTGRES_PASSWORD"
export POSTGRES_PASSWORD SPIRE_DB_PASSWORD
DSN="host=pg user=postgres password=$POSTGRES_PASSWORD dbname=netbird sslmode=disable client_encoding=UTF8"
cat > "$WORK/mgmt/management.json" <<JSON
{
  "DataStoreEncryptionKey": "$(openssl rand -base64 32)",
  "Stuns": [],
  "TURNConfig": {"TimeBasedCredentials": false, "CredentialsTTL": "12h0m0s", "Secret": "probe-unused", "Turns": []},
  "Relay": {"Addresses": ["rels://relay.zagros.example:443"], "CredentialsTTL": "24h", "Secret": "probe-unused-relay-secret"},
  "Signal": {"Proto": "http", "URI": "signal:10000", "Username": "", "Password": null},
  "ReverseZone": "in-addr.arpa.",
  "Datadir": "/var/lib/netbird",
  "HttpConfig": {"Address": "0.0.0.0:443", "LetsEncryptDomain": "",
                 "CertFile": "/svid/management-a-cert.pem", "CertKey": "/svid/management-a-key.pem",
                 "AuthAudience": "", "AuthIssuer": "", "OIDCConfigEndpoint": "", "IdpSignKeyRefreshEnabled": false},
  "StoreConfig": {"Engine": "postgres"},
  "IdpManagerConfig": {"ManagerType": "none"}
}
JSON
: > "$WORK/marker/migrations.allow"
chmod 0755 "$WORK"/server "$WORK"/agent "$WORK"/traefik "$WORK"/sock "$WORK"/front "$WORK"/mgmt "$WORK"/marker
chmod 0644 "$WORK"/server/server.conf "$WORK"/agent/agent.conf "$WORK"/traefik/dynamic.yml "$WORK"/front/* \
    "$WORK"/mgmt/management.json "$WORK"/marker/migrations.allow
chmod 0777 "$WORK"/svid-mgmt "$WORK"/svid-traefik "$WORK"/svid-other "$WORK"/bin

# --- bring-up ---------------------------------------------------------------
docker network create "$NET" >/dev/null
docker run -d --name "$TAG-pg" --network "$NET" --network-alias pg -e POSTGRES_PASSWORD "$PG_IMAGE" >/dev/null
wait_for 60 docker exec "$TAG-pg" pg_isready -U postgres -h 127.0.0.1 || die "postgres did not become ready"
for db in spire netbird; do
    docker exec -u postgres "$TAG-pg" psql -q -U postgres -c "CREATE DATABASE $db" >/dev/null
done

docker run -d --name "$TAG-server" --network "$NET" --network-alias spire-server -e SPIRE_DB_PASSWORD \
    -v "$WORK/server:/run/spire/config:ro" --tmpfs /opt/spire/data/server:uid=1000,gid=1000,mode=0700 \
    "$SERVER_IMAGE" -config /run/spire/config/server.conf -expandEnv >/dev/null
wait_for 90 docker exec "$TAG-server" /opt/spire/bin/spire-server healthcheck -socketPath "$SERVER_SOCK" \
    || die "spire-server did not become healthy"
srv bundle show > "$WORK/agent/bundle.pem"
chmod 0644 "$WORK/agent/bundle.pem"

TOKEN="$(srv token generate -spiffeID "spiffe://$TD/node/probe" | sed -n 's/^Token: //p')"
[ -n "$TOKEN" ] || die "spire-server issued no join token"
# The unix workload attestor reads each caller's uid from /proc, so the agent
# shares the host's process namespace.
docker run -d --name "$TAG-agent" --network "$NET" --pid host --user 0 \
    -v "$WORK/agent:/run/spire/config:ro" -v "$WORK/sock:$AGENT_SOCK_DIR" --tmpfs /opt/spire/data/agent \
    -v "$WORK/svid-mgmt:/out/mgmt" -v "$WORK/svid-traefik:/out/traefik" -v "$WORK/svid-other:/out/other" \
    "$AGENT_IMAGE" -config /run/spire/config/agent.conf -joinToken "$TOKEN" >/dev/null
wait_for 60 test -S "$WORK/sock/agent.sock" || die "spire-agent opened no Workload API socket"

entry() { # <spiffe id> <uid> [entry create args]
    id="$1"; uid="$2"; shift 2
    srv entry create -parentID "spiffe://$TD/spire/agent/join_token/$TOKEN" -spiffeID "$id" \
        -selector "unix:uid:$uid" -x509SVIDTTL 3600 "$@" >/dev/null || die "entry create $id failed"
}
entry "$TRAEFIK_ID" 0
# The DNS name is for the probe's direct requests (curl checks the host name);
# Traefik's SPIFFE transport checks the SPIFFE ID only.
entry "$MGMT_ID" 65532 -dns management-a
entry "$OTHER_ID" 4242
fetch() { # <uid> <out dir name>
    docker exec -u "$1" "$TAG-agent" /opt/spire/bin/spire-agent api fetch x509 \
        -socketPath "$AGENT_SOCK_DIR/agent.sock" -write "/out/$2" >/dev/null 2>&1
}
wait_for 60 fetch 65532 mgmt || die "no SVID for management"
wait_for 30 fetch 0 traefik || die "no SVID for the Traefik identity"
wait_for 30 fetch 4242 other || die "no SVID for the other identity"
docker run --rm --user 0 -v "$WORK:/w" --entrypoint sh "$PG_IMAGE" -c 'chmod 0644 /w/svid-*/*' \
    || die "could not make the fetched SVIDs readable"
# spire-agent writes svid.0.pem, svid.0.key and bundle.0.pem; management reads
# the names a spiffe-helper would write.
cp "$WORK/svid-mgmt/svid.0.pem" "$WORK/svid-mgmt/management-a-cert.pem"
cp "$WORK/svid-mgmt/svid.0.key" "$WORK/svid-mgmt/management-a-key.pem"
cp "$WORK/svid-mgmt/bundle.0.pem" "$WORK/svid-mgmt/spire-bundle.pem"
chmod 0644 "$WORK"/svid-mgmt/management-a-cert.pem "$WORK"/svid-mgmt/management-a-key.pem "$WORK"/svid-mgmt/spire-bundle.pem

docker run -d --name "$TAG-mgmt" --network "$NET" --network-alias management-real -p 127.0.0.1::443 \
    -v "$WORK/mgmt/management.json:/etc/netbird/management.json:ro" -v "$WORK/svid-mgmt:/svid:ro" \
    -v "$WORK/marker:/opt/netbird-ha" \
    -e NB_DISABLE_GEOLOCATION=true -e NETBIRD_MIGRATION_MARKER=/opt/netbird-ha/migrations.allow \
    -e NETBIRD_STORE_ENGINE_POSTGRES_DSN="$DSN" \
    -e GOAT_TLS_CLIENT_CA_FILE=/svid/spire-bundle.pem -e GOAT_TLS_CLIENT_SPIFFE_IDS="$TRAEFIK_ID" \
    "$MGMT_IMAGE" management --log-file console >/dev/null
MP=""
for _ in $(seq 1 30); do
    MP="$(docker port "$TAG-mgmt" 443/tcp 2>/dev/null | sed -n 's/^127\.0\.0\.1:\([0-9]*\)$/\1/p' | head -1)"
    [ -n "$MP" ] && break; sleep 1
done
[ -n "$MP" ] || die "no published port for management"

# Direct requests to management, as Traefik's identity or another.
api_direct() { # <cert dir or none> [curl args]: the REST API's HTTP status, 000 when refused
    dir="$1"; shift
    if [ "$dir" = none ]; then set -- "$@"; else set -- --cert "$WORK/$dir/svid.0.pem" --key "$WORK/$dir/svid.0.key" "$@"; fi
    curl -s -o /dev/null -w '%{http_code}' --max-time 5 --cacert "$WORK/svid-mgmt/bundle.0.pem" \
        --resolve "management-a:$MP:127.0.0.1" "$@" "https://management-a:$MP/api/users" 2>/dev/null || true
}
up=""
for _ in $(seq 1 120); do
    [ "$(docker inspect -f '{{.State.Running}}' "$TAG-mgmt")" = true ] || break
    case "$(api_direct svid-traefik)" in 000|"") ;; *) up=1; break ;; esac
    sleep 1
done
[ -n "$up" ] || die "management did not answer its REST API to Traefik's SVID: $(curl -sS -o /dev/null --max-time 5 \
    --cacert "$WORK/svid-mgmt/bundle.0.pem" --cert "$WORK/svid-traefik/svid.0.pem" --key "$WORK/svid-traefik/svid.0.key" \
    --resolve "management-a:$MP:127.0.0.1" "https://management-a:$MP/api/users" 2>&1 | head -2)"

docker build -q -t "$TAG-bootstrap" "$REPO/ops/mgmt-host-bootstrap" >/dev/null \
    || die "could not build mgmt-host-bootstrap (ops/mgmt-host-bootstrap/Dockerfile)"
boot() { docker run --rm --network "$NET" "$TAG-bootstrap" --dsn "$DSN" "$@"; }
field() { sed -n "s/^[[:space:]]*$1[[:space:]]*//p" | head -1; }

docker run --rm -v "$HOPTAP_SRC:/src/hoptap:ro" -v "$WORK/bin:/b" -e GOTOOLCHAIN=local -e CGO_ENABLED=0 \
    "$GO_IMAGE" go build -trimpath -o /b/hoptap /src/hoptap/main.go || die "could not build hoptap"
docker run -d --name "$TAG-hoptap" --network "$NET" --network-alias management-a -v "$WORK/bin:/b:ro" \
    "$GO_IMAGE" /b/hoptap -listen :443 -to management-real:443 >/dev/null
docker run -d --name "$TAG-signal" --network "$NET" --network-alias signal "$SIGNAL_IMAGE" \
    --port 10000 --log-file console >/dev/null

# Traefik runs as root in its image, which is the uid the Traefik entry selects.
# websecure's zero respondingTimeouts are the mgmt-host compose file's
# (ops/compose/mgmt-host/docker-compose.yml): at Traefik v3's 60 s readTimeout
# default the peers' ManagementService/Job stream, which keeps its request open,
# ends in HTTP 504 every minute.
docker run -d --name "$TAG-traefik" --network "$NET" --network-alias "$NAME" -p 127.0.0.1::443 -p 127.0.0.1::8080 \
    -v "$WORK/traefik:/etc/traefik/dynamic:ro" -v "$WORK/front:/front:ro" -v "$WORK/sock:$AGENT_SOCK_DIR:ro" \
    "$TRAEFIK_IMAGE" --providers.file.directory=/etc/traefik/dynamic \
    --entrypoints.websecure.address=:443 --entrypoints.plain.address=:8080 \
    --entrypoints.websecure.transport.respondingTimeouts.readTimeout=0 \
    --entrypoints.websecure.transport.respondingTimeouts.writeTimeout=0 \
    --entrypoints.websecure.transport.respondingTimeouts.idleTimeout=0 \
    --spiffe.workloadAPIAddr="unix://$AGENT_SOCK_DIR/agent.sock" --log.level=INFO >/dev/null
TP=""; PP=""
for _ in $(seq 1 30); do
    TP="$(docker port "$TAG-traefik" 443/tcp 2>/dev/null | sed -n 's/^127\.0\.0\.1:\([0-9]*\)$/\1/p' | head -1)"
    PP="$(docker port "$TAG-traefik" 8080/tcp 2>/dev/null | sed -n 's/^127\.0\.0\.1:\([0-9]*\)$/\1/p' | head -1)"
    [ -n "$TP" ] && [ -n "$PP" ] && break; sleep 1
done
[ -n "$TP" ] && [ -n "$PP" ] || die "no published ports for Traefik"

# --- listener ---------------------------------------------------------------
if docker logs "$TAG-mgmt" 2>&1 | grep -q -F "client certificate required, SPIFFE IDs $TRAEFIK_ID"; then
    pass "listener: management logs TLS 1.3 with a client certificate required, SPIFFE IDs $TRAEFIK_ID"
else
    fail "listener: management logged no client-certificate rule for $TRAEFIK_ID"
fi
code="$(api_direct svid-traefik)"
case "$code" in 000|"") fail "listener: Traefik's SVID got no answer from the REST API" ;;
    *) pass "listener: Traefik's SVID reaches the REST API directly (HTTP $code)" ;; esac
code="$(api_direct none)"
[ "$code" = 000 ] && pass "listener: refuses a client with no certificate" \
    || fail "listener: a client with no certificate got HTTP $code"
code="$(api_direct svid-other)"
[ "$code" = 000 ] && pass "listener: refuses a valid SVID that is not Traefik's ($OTHER_ID)" \
    || fail "listener: $OTHER_ID got HTTP $code"
code="$(api_direct svid-traefik --tls-max 1.2)"
[ "$code" = 000 ] && pass "listener: refuses TLS 1.2 with Traefik's SVID" \
    || fail "listener: TLS 1.2 with Traefik's SVID got HTTP $code"

# --- peers ------------------------------------------------------------------
ACCOUNT="$(boot create-account --owner probe@zagros.example --site-name probe | field account_id:)"
[ -n "$ACCOUNT" ] || die "create-account returned no account_id"
KEY="$(boot create-setup-key --account "$ACCOUNT" --role peer --ttl 1h --name probe-key --usage 0 | field plaintext:)"
[ -n "$KEY" ] || die "create-setup-key returned no key"

peer() { # <name>
    PEERS="$PEERS peer-$1"
    docker run -d --name "$TAG-peer-$1" --network "$NET" --cap-add NET_ADMIN --cap-add SYS_ADMIN \
        --device /dev/net/tun -v "$WORK/front/ca.pem:/front-ca.pem:ro" -e SSL_CERT_FILE=/front-ca.pem \
        -e NB_MANAGEMENT_URL="https://$NAME:443" -e NB_SETUP_KEY="$KEY" -e NB_HOSTNAME="probe-$1" \
        -e NB_LOG_LEVEL=info "$PEER_IMAGE" >/dev/null
}
status() { docker exec "$TAG-peer-$1" netbird status -d 2>/dev/null || true; }
mgmt_connected() { status "$1" | grep -q -E '^Management: Connected'; }
listed() { boot list-peers --account "$ACCOUNT" 2>/dev/null | grep -F "probe-$1" | grep -q -w true; }

peer a
peer b
if wait_for 90 mgmt_connected a && wait_for 30 mgmt_connected b; then
    pass "peers: two peers enroll through Traefik and report management connected"
else
    fail "peers: a peer did not connect to management through Traefik ($(status a | grep -m1 '^Management' || echo none))"
fi
if wait_for 60 listed a && wait_for 30 listed b; then
    pass "peers: management lists both peers as connected, so each Sync stream is open over the hop"
else
    fail "peers: management does not list both peers as connected ($(boot list-peers --account "$ACCOUNT" 2>&1 | tr '\n' ';'))"
fi

# --- hop --------------------------------------------------------------------
taps="$(docker logs "$TAG-hoptap" 2>/dev/null | grep '^{' || true)"
n="$(printf '%s\n' "$taps" | grep -c '"tls":true' || true)"
first="$(printf '%s\n' "$taps" | grep '"tls":true' | grep -v '"error"' | head -1)"
echo "    hoptap: $n TLS handshakes; first: $first"
grp="$(printf '%s' "$first" | sed -n 's/.*"group":"\([^"]*\)".*/\1/p')"
hrr="$(printf '%s' "$first" | sed -n 's/.*"hrr":\([a-z]*\).*/\1/p')"
ver="$(printf '%s' "$first" | sed -n 's/.*"version":"\([^"]*\)".*/\1/p')"
offered="$(printf '%s' "$first" | sed -n 's/.*"offered":\[\([^]]*\)\].*/\1/p' | tr -d '"')"
if [ "$ver" = "TLS 1.3" ]; then
    pass "hop: Traefik to management is TLS 1.3 ($(printf '%s' "$first" | sed -n 's/.*"cipher":"\([^"]*\)".*/\1/p'))"
else
    fail "hop: Traefik to management negotiated '${ver:-nothing}'"
fi
case "$grp" in
    SecP256r1MLKEM768|CurveP256|CurveP384)
        pass "hop: Traefik offers [$offered]; management chose $grp, HelloRetryRequest=$hrr" ;;
    *) fail "hop: the hop ended on '${grp:-nothing}' (Traefik offered [$offered])" ;;
esac
if printf '%s\n' "$taps" | grep '"tls":true' | grep -q -v -E '"group":"(SecP256r1MLKEM768|CurveP256|CurveP384)"'; then
    fail "hop: a handshake ended outside SecP256r1MLKEM768, P-256, P-384: $(printf '%s\n' "$taps" | grep '"tls":true' | grep -v -E '"group":"(SecP256r1MLKEM768|CurveP256|CurveP384)"' | head -1)"
else
    pass "hop: every one of the $n handshakes ended on SecP256r1MLKEM768, P-256 or P-384"
fi

# --- stream -----------------------------------------------------------------
echo "    holding the peers' streams for $HOLD s"
sleep "$HOLD"
if mgmt_connected a && mgmt_connected b && listed a && listed b; then
    pass "stream: after $HOLD s both peers still report management connected and management lists both connected"
else
    fail "stream: after $HOLD s a peer lost management ($(status a | grep -m1 '^Management' || echo none); $(status b | grep -m1 '^Management' || echo none))"
fi
peer c
if wait_for 90 mgmt_connected c && wait_for 30 listed c; then
    pass "stream: a third peer enrolls after the hold and management lists it connected"
else
    fail "stream: the third peer did not connect ($(status c | grep -m1 '^Management' || echo none))"
fi
for peerx in a b; do
    check_peer_log "$peerx" "$TAG-peer-$peerx"
done

# --- control ----------------------------------------------------------------
code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 "http://127.0.0.1:$PP/api/users" || true)"
[ "$code" = 502 ] && pass "control: Traefik dialing management without a client certificate gets HTTP 502" \
    || fail "control: Traefik without a client certificate got HTTP $code, expected 502"

check_mgmt_log "$TAG-mgmt"
echo "    images: management $MGMT_IMAGE; traefik $TRAEFIK_IMAGE; peer $PEER_IMAGE; module $MODULE"
[ "$FAILS" -eq 0 ] || exit 1
