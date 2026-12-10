#!/usr/bin/env bash
# listener-mtls-probe.sh: Traefik to an oauth2-proxy door (oauth2-proxy-<name>)
# over mutual TLS with SPIFFE certificates, both ends as they render (ADR 1302
# decisions 2 and 4, ADR 1305 decision 1; validated-encryption-every-hop.md
# section 1 row 7). By default the door is the admit door's sign-in of a
# service named wiki (oauth2-proxy-ext-wiki); with ROUTE_FILE it is the door a
# surface's own route file addresses (authenticated-doors.yml).
#
# It starts a SPIRE server and agent and takes real SVIDs from them for
# spiffe://<td>/oauth2-proxy-<name> and a second identity; Traefik takes its
# own, spiffe://<td>/traefik, from the agent's Workload API (selector
# unix:uid:0). An OIDC issuer in FIPS mode stands in for Hydra
# (ops/oauth2-proxy-fips/tests/oidcissuer). oauth2-proxy runs with the env file
# the oauth2-proxy-surface role renders with oauth2_proxy_surface_listener_mtls
# on; Traefik runs the admit door's service and serversTransport as
# traefik-acme/mgmt-dynamic.yml.j2 renders them with traefik_backend_mtls and
# admit_door_listener_mtls on, or the route file's service and serversTransport
# unchanged, its router moved to the plain entry point web
# (listener-mtls/render.py). Between the two,
# hoptap relays the hop unchanged and reports its handshake. A person signs in
# through Traefik, and the request crosses the hop to a plain stand-in service.
#
# Checks, printed in the shared probe format with an id (lm-N):
#   module    lm-1, lm-2 the oauth2-proxy binary carries GOFIPS140 and runs with
#             GODEBUG=fips140=only
#   approved  lm-3 a signed-in request through Traefik reaches the service;
#             lm-4 the hop carried TLS 1.3 with AES-GCM; lm-5 the door's 4443
#             completes TLS 1.3 AES-256-GCM over P-256 with Traefik's SVID, the
#             door's SVID verified against the SPIRE bundle
#   refused   at the door's 4443: lm-6 no client certificate; lm-7 a valid SVID
#             that is not Traefik's; lm-8 TLS 1.3 ChaCha20 only; lm-9 TLS 1.2
#             ChaCha20 only; lm-10 X25519 only; lm-11 X25519MLKEM768 only (a FIPS
#             Go client); and at Traefik: lm-12 the door restarted with another
#             SVID is refused (HTTP 5xx, not the service)
#   group     lm-13 Traefik's handshakes end on SecP256r1MLKEM768 after one
#             HelloRetryRequest (its SPIFFE transport takes no group list);
#             lm-14 a FIPS Go client offering SecP256r1MLKEM768 first ends on it;
#             lm-15 P-384 alone connects
#   door      lm-16 a request with no session through Traefik is sent to the
#             issuer (HTTP 302); with DOOR_API_PATH, lm-17 it answers 401
#             there; with DOOR_SKIP_AUTH_PATH, lm-18 it answers 200 there;
#             lm-20 a signed-in websocket upgrade through Traefik and the
#             door's 4443 comes back 101 from the service
#   rollback  with ROUTE_FILE_OFF (the same route rendered with the switch
#             off): lm-19 Traefik on that file reaches the service through the
#             door's 4180 over plain HTTP, which stayed up beside 4443
#
# Usage: listener-mtls-probe.sh O2P_IMAGE TRAEFIK_IMAGE SPIRE_SERVER_IMAGE SPIRE_AGENT_IMAGE
# Environment, all optional:
#   ROUTE_FILE           a surface's rendered route file with its listener switch on
#   ROUTE_FILE_OFF       the same route rendered with the switch off (needs ROUTE_FILE)
#   DOOR_API_ROUTES      the door's api_routes regex, and DOOR_API_PATH a path it matches
#   DOOR_SKIP_AUTH_ROUTES the door's skip_auth_routes regex, and DOOR_SKIP_AUTH_PATH a path it matches
# Needs: docker, openssl 3, curl, python3 with ansible-playbook, jinja2 and
# pyyaml. Bash 3.2. Exit 0 when every check passes, 1 on a failed check, 2 on
# bad arguments.
set -euo pipefail

usage() { echo "usage: listener-mtls-probe.sh O2P_IMAGE TRAEFIK_IMAGE SPIRE_SERVER_IMAGE SPIRE_AGENT_IMAGE" >&2; exit 2; }
[ "$#" -eq 4 ] || usage
O2P_IMAGE="$1"; TRAEFIK_IMAGE="$2"; SERVER_IMAGE="$3"; AGENT_IMAGE="$4"

HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../../../../.." && pwd)"
PG_IMAGE="${PG_IMAGE:-postgres:16.4@sha256:e62fbf9d3e2b49816a32c400ed2dba83e3b361e6833e624024309c35d334b412}"
GO_IMAGE="${GO_IMAGE:-$(sed -n 's/^FROM \(golang:[^ ]*\) AS gobuild$/\1/p' "$REPO/ops/oauth2-proxy-fips/Dockerfile")}"
[ -n "$GO_IMAGE" ] || { echo "FATAL no gobuild image in ops/oauth2-proxy-fips/Dockerfile" >&2; exit 2; }
MODULE="v1.0.0-c2097c7c"

ROUTE_FILE="${ROUTE_FILE:-}"; ROUTE_FILE_OFF="${ROUTE_FILE_OFF:-}"
DOOR_API_PATH="${DOOR_API_PATH:-}"; DOOR_SKIP_AUTH_PATH="${DOOR_SKIP_AUTH_PATH:-}"
[ -z "$ROUTE_FILE" ] || [ -f "$ROUTE_FILE" ] || { echo "ROUTE_FILE $ROUTE_FILE is not a file" >&2; exit 2; }
[ -z "$ROUTE_FILE_OFF" ] || { [ -n "$ROUTE_FILE" ] && [ -f "$ROUTE_FILE_OFF" ]; } \
    || { echo "ROUTE_FILE_OFF needs ROUTE_FILE and must be a file" >&2; exit 2; }
[ -z "$DOOR_API_PATH" ] || [ -n "${DOOR_API_ROUTES:-}" ] || { echo "DOOR_API_PATH needs DOOR_API_ROUTES" >&2; exit 2; }
[ -z "$DOOR_SKIP_AUTH_PATH" ] || [ -n "${DOOR_SKIP_AUTH_ROUTES:-}" ] \
    || { echo "DOOR_SKIP_AUTH_PATH needs DOOR_SKIP_AUTH_ROUTES" >&2; exit 2; }
export DOOR_API_ROUTES DOOR_SKIP_AUTH_ROUTES
EMAIL="probe@example.org"
SERVER_SOCK="/tmp/spire-server/private/api.sock"
AGENT_SOCK_DIR="/run/spire/sockets"

TAG="o2p-listener-$$"
WORK="$(mktemp -d)"
NET="$TAG"
FAILS=0
PROBE="listener-mtls-probe"

pass() { printf 'PASS  %s\n' "$*"; }
fail() { printf 'FAIL  %s\n' "$*"; FAILS=$((FAILS + 1)); }
die() { printf 'FAIL  setup: %s\n' "$*"; FAILS=$((FAILS + 1)); exit 1; }

cleanup() {
    rc=$?
    if [ "$rc" -ne 0 ] || [ "$FAILS" -ne 0 ]; then
        for c in server agent issuer o2p tap traefik; do
            docker inspect "$TAG-$c" >/dev/null 2>&1 || continue
            echo "--- last log lines: $c"
            docker logs --tail 30 "$TAG-$c" 2>&1 | grep -v -i -E 'password|secret|token=' || true
        done
    fi
    for c in traefik tap o2p svc issuer agent server pg; do docker rm -f "$TAG-$c" >/dev/null 2>&1 || true; done
    docker network rm "$NET" >/dev/null 2>&1 || true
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
port_of() { { docker port "$1" "$2/tcp" 2>/dev/null || true; } | sed -n 's/^127\.0\.0\.1:\([0-9]*\)$/\1/p' | head -1; }

# --- both ends as they render -------------------------------------------------
mkdir -p "$WORK/etc" "$WORK/bin" "$WORK/server" "$WORK/agent" "$WORK/sock" \
    "$WORK/svid-door" "$WORK/svid-traefik" "$WORK/svid-other" "$WORK/o2p" "$WORK/o2p-other" "$WORK/traefik"
# Without a route file, the render test's admit door: service wiki on goatnet site zagros-b.
if [ -n "$ROUTE_FILE" ]; then
    # shellcheck disable=SC2086
    python3 "$HERE/listener-mtls/render.py" "$WORK/etc" - svc 9000 "$ROUTE_FILE" $ROUTE_FILE_OFF \
        || die "could not render the door's env file or read the route file"
else
    python3 "$HERE/listener-mtls/render.py" "$WORK/etc" wiki.zagros-b.zagros.example.org svc 9000 \
        || die "could not render the door's env file and Traefik's service"
fi
HOST="$(sed -n 's/^HOST=//p' "$WORK/etc/route.vars")"
NAME="$(sed -n 's/^NAME=//p' "$WORK/etc/route.vars")"
TD="$(sed -n 's/^TD=//p' "$WORK/etc/route.vars")"
[ -n "$HOST" ] && [ -n "$NAME" ] && [ -n "$TD" ] || die "the render named no host, door or trust domain"
DOOR_HOST="oauth2-proxy-$NAME"
DOOR_ID="spiffe://$TD/$DOOR_HOST"
TRAEFIK_ID="spiffe://$TD/traefik"
OTHER_ID="spiffe://$TD/oauth2-proxy-$NAME-other"
echo "door $DOOR_HOST at $HOST, trust domain $TD${ROUTE_FILE:+, route $(basename "$ROUTE_FILE")}"
grep -q '^OAUTH2_PROXY_HTTPS_ADDRESS=0.0.0.0:4443$' "$WORK/etc/door.env" || die "the rendered env file serves no 4443"
grep -q "url: https://$DOOR_HOST:4443" "$WORK/etc/dynamic.yml" || die "the rendered Traefik service does not dial 4443"
cp "$WORK/etc/dynamic.yml" "$WORK/traefik/dynamic.yml"
CLIENT_ID="$(sed -n 's/^OAUTH2_PROXY_CLIENT_ID=//p' "$WORK/etc/door.env")"
sed -n 's/^OAUTH2_PROXY_CLIENT_SECRET=//p' "$WORK/etc/door.env" | tr -d '\n' > "$WORK/etc/client-secret"

# The issuer's web certificate, from a throwaway CA that is not the SPIRE bundle.
openssl ecparam -name prime256v1 -genkey -noout -out "$WORK/ca.key" 2>/dev/null
openssl req -x509 -new -key "$WORK/ca.key" -sha256 -days 1 -subj "/CN=listener probe CA" -out "$WORK/etc/ca.pem" 2>/dev/null
openssl ecparam -name prime256v1 -genkey -noout -out "$WORK/etc/issuer.key" 2>/dev/null
openssl req -new -key "$WORK/etc/issuer.key" -subj "/CN=issuer" -out "$WORK/issuer.csr" 2>/dev/null
printf 'subjectAltName=DNS:issuer\nextendedKeyUsage=serverAuth\n' > "$WORK/issuer.ext"
openssl x509 -req -in "$WORK/issuer.csr" -CA "$WORK/etc/ca.pem" -CAkey "$WORK/ca.key" -CAcreateserial -days 1 \
    -sha256 -extfile "$WORK/issuer.ext" -out "$WORK/etc/issuer.crt" 2>/dev/null

# --- the issuer, hoptap and tlsgroup, built with GOFIPS140 in the oauth2-proxy Go image
docker run --rm --user "$(id -u):$(id -g)" \
    -v "$REPO/ops/oauth2-proxy-fips/tests/oidcissuer:/src/oidcissuer:ro" \
    -v "$HERE/upstream-mtls-e2e/hoptap:/src/hoptap:ro" \
    -v "$REPO/ops/ansible/roles/traefik/tests/backend-mtls/tlsgroup:/src/tlsgroup:ro" \
    -v "$WORK/bin:/out" -e HOME=/tmp -e GOCACHE=/tmp/gocache -e GOFIPS140="$MODULE" -e GOTOOLCHAIN=local -e CGO_ENABLED=0 \
    "$GO_IMAGE" sh -c '
        set -e
        for p in oidcissuer hoptap tlsgroup; do
            go build -trimpath -o "/out/$p" "/src/$p/main.go"
            go version -m "/out/$p" | grep -q "GOFIPS140=$GOFIPS140"
        done' || die "could not build the issuer, hoptap and tlsgroup with GOFIPS140=$MODULE"

# --- SPIRE: server, agent, three entries ------------------------------------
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
chmod 0755 "$WORK" "$WORK"/server "$WORK"/agent "$WORK"/sock "$WORK"/etc "$WORK"/bin \
    "$WORK"/o2p "$WORK"/o2p-other "$WORK"/traefik
chmod 0644 "$WORK"/server/server.conf "$WORK"/agent/agent.conf "$WORK"/etc/*
chmod 0777 "$WORK"/svid-door "$WORK"/svid-traefik "$WORK"/svid-other

POSTGRES_PASSWORD="$(openssl rand -hex 16)"
SPIRE_DB_PASSWORD="$POSTGRES_PASSWORD"
export POSTGRES_PASSWORD SPIRE_DB_PASSWORD

docker network create "$NET" >/dev/null
docker run -d --name "$TAG-pg" --network "$NET" --network-alias pg -e POSTGRES_PASSWORD "$PG_IMAGE" >/dev/null
wait_for 60 docker exec "$TAG-pg" pg_isready -U postgres -h 127.0.0.1 || die "postgres did not become ready"
wait_for 30 docker exec -u postgres "$TAG-pg" psql -q -U postgres -c "CREATE DATABASE spire" \
    || die "could not create the spire database"
docker run -d --name "$TAG-server" --network "$NET" --network-alias spire-server -e SPIRE_DB_PASSWORD \
    -v "$WORK/server:/run/spire/config:ro" --tmpfs /opt/spire/data/server:uid=1000,gid=1000,mode=0700 \
    "$SERVER_IMAGE" -config /run/spire/config/server.conf -expandEnv >/dev/null
wait_for 90 docker exec "$TAG-server" /opt/spire/bin/spire-server healthcheck -socketPath "$SERVER_SOCK" \
    || die "spire-server did not become healthy"
srv bundle show > "$WORK/agent/bundle.pem"
chmod 0644 "$WORK/agent/bundle.pem"
cp "$WORK/agent/bundle.pem" "$WORK/bundle.pem"
TOKEN="$(srv token generate -spiffeID "spiffe://$TD/node/probe" | sed -n 's/^Token: //p')"
[ -n "$TOKEN" ] || die "spire-server issued no join token"
# The unix workload attestor reads each caller's uid from /proc, so the agent
# shares the host's process namespace.
docker run -d --name "$TAG-agent" --network "$NET" --pid host --user 0 \
    -v "$WORK/agent:/run/spire/config:ro" -v "$WORK/sock:$AGENT_SOCK_DIR" --tmpfs /opt/spire/data/agent \
    -v "$WORK/svid-door:/out/door" -v "$WORK/svid-traefik:/out/traefik" -v "$WORK/svid-other:/out/other" \
    "$AGENT_IMAGE" -config /run/spire/config/agent.conf -joinToken "$TOKEN" >/dev/null
wait_for 60 test -S "$WORK/sock/agent.sock" || die "spire-agent opened no Workload API socket"
entry() { # <spiffe id> <uid>
    srv entry create -parentID "spiffe://$TD/spire/agent/join_token/$TOKEN" -spiffeID "$1" \
        -selector "unix:uid:$2" -x509SVIDTTL 3600 >/dev/null || die "entry create $1 failed"
}
entry "$DOOR_ID" 1001
entry "$OTHER_ID" 4242
entry "$TRAEFIK_ID" 0
fetch() { # <uid> <out dir name>
    docker exec -u "$1" "$TAG-agent" /opt/spire/bin/spire-agent api fetch x509 \
        -socketPath "$AGENT_SOCK_DIR/agent.sock" -write "/out/$2" >/dev/null 2>&1
}
wait_for 60 fetch 1001 door || die "no SVID for the door"
wait_for 30 fetch 4242 other || die "no SVID for the other identity"
wait_for 30 fetch 0 traefik || die "no SVID for the Traefik identity"
# spire-agent writes svid.0.pem, svid.0.key and bundle.0.pem, the key at 0600
# for the fetching uid; the images and openssl here read them as other users.
docker run --rm --user 0 -v "$WORK:/w" --entrypoint sh "$PG_IMAGE" -c 'chmod 0644 /w/svid-*/*' \
    || die "could not make the fetched SVIDs readable"
# The door reads the file names its spiffe-helper writes.
for pair in "svid-door o2p" "svid-other o2p-other"; do
    set -- $pair
    cp "$WORK/$1/svid.0.pem" "$WORK/$2/svid.pem"
    cp "$WORK/$1/svid.0.key" "$WORK/$2/svid-key.pem"
    cp "$WORK/$1/bundle.0.pem" "$WORK/$2/bundle.pem"
done
chmod 0644 "$WORK"/o2p/* "$WORK"/o2p-other/* "$WORK"/traefik/dynamic.yml

# --- the service, the issuer, the door, the tap, Traefik ----------------------
docker run -d --name "$TAG-svc" --network "$NET" --network-alias svc -v "$WORK/bin:/b:ro" \
    "$GO_IMAGE" /b/hoptap -echo :9000 >/dev/null
docker run -d --name "$TAG-issuer" --network "$NET" --network-alias issuer -p 127.0.0.1::443 \
    -v "$WORK/etc:/e:ro" -v "$WORK/bin:/b:ro" -e GODEBUG=fips140=only \
    "$GO_IMAGE" /b/oidcissuer -addr :443 -issuer https://issuer -cert /e/issuer.crt -key /e/issuer.key \
    -client-id "$CLIENT_ID" -client-secret-file /e/client-secret -email "$EMAIL" >/dev/null
IP="$(port_of "$TAG-issuer" 443)"
[ -n "$IP" ] || die "no published port for the issuer"
wait_for 60 curl -sf --cacert "$WORK/etc/ca.pem" --connect-to "issuer:443:127.0.0.1:$IP" \
    https://issuer/.well-known/openid-configuration || die "the issuer did not become ready"
door() { # <svid dir>: the door with the rendered env file; the issuer stands in for Hydra
    docker run -d --name "$TAG-o2p" --network "$NET" --network-alias o2p-real -p 127.0.0.1::4443 -p 127.0.0.1::4180 \
        -v "$WORK/etc:/etc/probe:ro" -v "$WORK/$1:/svid:ro" --env-file "$WORK/etc/door.env" \
        -e OAUTH2_PROXY_OIDC_ISSUER_URL=https://issuer -e OAUTH2_PROXY_PROVIDER_CA_FILES=/etc/probe/ca.pem \
        "$O2P_IMAGE" >/dev/null
    wait_for 60 door_ready
}
# Ready when 4443 answers /ping to Traefik's SVID. An image without the
# client-certificate options turns 4180 off once a certificate is set, so
# 4443 is the listener every image serves here.
door_ready() {
    curl -sfk --cert "$WORK/svid-traefik/svid.0.pem" --key "$WORK/svid-traefik/svid.0.key" \
        -H "Host: $HOST" "https://127.0.0.1:$(port_of "$TAG-o2p" 4443)/ping"
}
door o2p || die "oauth2-proxy did not become ready"
DP="$(port_of "$TAG-o2p" 4443)"
# hoptap answers for oauth2-proxy-<name>, the name Traefik dials, and relays
# to the door unchanged.
docker run -d --name "$TAG-tap" --network "$NET" --network-alias "$DOOR_HOST" -v "$WORK/bin:/b:ro" \
    "$GO_IMAGE" /b/hoptap -listen :4443 -to o2p-real:4443 >/dev/null
docker run -d --name "$TAG-traefik" --network "$NET" -p 127.0.0.1::80 \
    -v "$WORK/traefik:/etc/traefik/dynamic:ro" -v "$WORK/sock:$AGENT_SOCK_DIR:ro" \
    "$TRAEFIK_IMAGE" --providers.file.directory=/etc/traefik/dynamic --entrypoints.web.address=:80 \
    --spiffe.workloadAPIAddr="unix://$AGENT_SOCK_DIR/agent.sock" --log.level=INFO >/dev/null
OP="$(port_of "$TAG-traefik" 80)"
[ -n "$OP" ] || die "Traefik did not start (no published port)"
wait_for 60 curl -sf -H "Host: $HOST" "http://127.0.0.1:$OP/ping" || die "the door did not answer through Traefik"

# --- module -----------------------------------------------------------------
bin="$WORK/oauth2-proxy.bin"
docker cp -q "$TAG-o2p:/bin/oauth2-proxy" "$bin"
if grep -a -q -F "$(printf '\tGOFIPS140=%s' "$MODULE")" "$bin"; then
    pass "module: lm-1 the door's oauth2-proxy binary is built with GOFIPS140=$MODULE"
else
    fail "module: lm-1 the door's oauth2-proxy binary does not carry GOFIPS140=$MODULE"
fi
rm -f "$bin"
if docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$TAG-o2p" | grep -qx 'GODEBUG=fips140=only'; then
    pass "module: lm-2 the door's oauth2-proxy runs with GODEBUG=fips140=only"
else
    fail "module: lm-2 the door's oauth2-proxy does not run with GODEBUG=fips140=only"
fi

# --- sign-in through Traefik, then a request across the hop -----------------
hdr() { tr -d '\r' | sed -n "s/^$1: *//Ip"; }
cookies() { hdr set-cookie | sed 's/;.*//' | grep -v '^[^=]*=$' | paste -sd ';' - | sed 's/;/; /g'; }
H1="$(curl -s -o /dev/null -D - -H "Host: $HOST" "http://127.0.0.1:$OP/oauth2/start?rd=%2Fhello")"
C1="$(printf '%s\n' "$H1" | cookies)"; AUTH="$(printf '%s\n' "$H1" | hdr location)"
H2="$(curl -s -o /dev/null -D - --cacert "$WORK/etc/ca.pem" --connect-to "issuer:443:127.0.0.1:$IP" "$AUTH")"
CB="$(printf '%s\n' "$H2" | hdr location)"
H3="$(curl -s -o /dev/null -D - -H "Host: $HOST" -H "Cookie: $C1" "http://127.0.0.1:$OP/oauth2/callback?${CB#*\?}")"
SESS="$(printf '%s\n' "$H3" | cookies | tr ';' '\n' | sed 's/^ //' | grep '^_oauth2_proxy' | grep -v csrf | paste -sd ';' - | sed 's/;/; /g')"
[ -n "$SESS" ] || die "the sign-in set no session cookie"
request() { # <path>: "<status> <body>"
    curl -s -o "$WORK/body" -w '%{http_code}' -H "Host: $HOST" -H "Cookie: $SESS" "http://127.0.0.1:$OP$1" || true
    printf ' %s\n' "$(head -c 200 "$WORK/body" 2>/dev/null | tr -d '\r\n')"
}
got="$(request /hello)"
case "$got" in
    "200 probe-upstream /hello") pass "approved: lm-3 a signed-in request through Traefik reaches the service behind the door (HTTP 200)" ;;
    *) fail "approved: lm-3 a signed-in request through Traefik did not reach the service ($got)" ;;
esac
tap="$(docker logs "$TAG-tap" 2>/dev/null | grep '"tls":true' | tail -1 || true)"
field() { printf '%s' "$tap" | sed -n "s/.*\"$1\":\"\\([^\"]*\\)\".*/\\1/p"; }
list() { printf '%s' "$tap" | sed -n "s/.*\"$1\":\\[\\([^]]*\\)\\].*/\\1/p" | tr -d '"'; }
case "$(field version) $(field cipher)" in
    "TLS 1.3 TLS_AES_"*"_GCM_"*) pass "approved: lm-4 the hop carried $(field version) $(field cipher)" ;;
    *) fail "approved: lm-4 the hop carried no TLS 1.3 AES-GCM handshake (${tap:-no TLS connection})" ;;
esac

tls() { # <svid dir or none> <openssl s_client args...>: "ok <cipher> <group>", "refused <alert>" or "noalert <error>"
    # In TLS 1.3 the server checks the client certificate after the client's
    # Finished, so a refusal arrives as an alert in place of the first reply:
    # a connection counts as accepted only when an HTTP status line comes back.
    dir="$1"; shift
    if [ "$dir" = none ]; then cert=""; else cert="-cert $WORK/$dir/svid.0.pem -key $WORK/$dir/svid.0.key"; fi
    if [ -z "$DP" ]; then echo "noalert no published port for the door's 4443"; return; fi
    # shellcheck disable=SC2086
    out="$(printf 'GET /ping HTTP/1.0\r\nHost: %s\r\n\r\n' "$HOST" \
        | openssl s_client -connect "127.0.0.1:$DP" -CAfile "$WORK/bundle.pem" -verify_return_error -ign_eof \
        $cert "$@" 2>&1 || true)"
    if printf '%s\n' "$out" | grep -q 'Verify return code: 0 (ok)' \
        && printf '%s\n' "$out" | grep -q -E 'HTTP/1\.[01] [0-9]{3}'; then
        printf 'ok %s %s\n' "$(printf '%s\n' "$out" | sed -n 's/.*Cipher is \([A-Z0-9_-]*\).*/\1/p' | grep -v '^0000$' | head -1)" \
            "$(printf '%s\n' "$out" | sed -n 's/^Negotiated TLS1.3 group: \(.*\)$/\1/p;s/^Peer Temp Key: \(.*\)$/\1/p' | head -1)"
    elif printf '%s\n' "$out" | grep -q -E 'alert [a-z ]+|alert number [0-9]+'; then
        printf 'refused %s\n' "$(printf '%s\n' "$out" | grep -o -E 'alert [a-z ]+|alert number [0-9]+' | sort -u | tr '\n' ' ' | sed 's/ $//')"
    else
        printf 'noalert %s\n' "$(printf '%s\n' "$out" | grep -i -m1 -E 'error|refused|errno' || echo 'no alert')"
    fi
}
got="$(tls svid-traefik -tls1_3 -ciphersuites TLS_AES_256_GCM_SHA384 -groups P-256)"
case "$got" in
    "ok TLS_AES_256_GCM_SHA384"*) pass "approved: lm-5 the door's 4443: TLS 1.3 TLS_AES_256_GCM_SHA384 over P-256 with Traefik's SVID, the door's SVID verified against the SPIRE bundle ($got)" ;;
    *) fail "approved: lm-5 the door's 4443 did not complete TLS 1.3 AES-256-GCM over P-256 with Traefik's SVID ($got)" ;;
esac

# --- refused at the door's 4443 ---------------------------------------------
refused() { # <id> <description> <svid dir> <openssl args...>
    id="$1"; what="$2"; dir="$3"; shift 3
    got="$(tls "$dir" "$@")"
    case "$got" in
        refused*) pass "refused: $id the door's 4443: $what (${got#refused })" ;;
        *) fail "refused: $id the door's 4443: $what was not refused with an alert ($got)" ;;
    esac
}
refused lm-6 "no client certificate" none -tls1_3 -ciphersuites TLS_AES_256_GCM_SHA384 -groups P-256
refused lm-7 "a valid SVID that is not Traefik's ($OTHER_ID)" svid-other -tls1_3 -ciphersuites TLS_AES_256_GCM_SHA384 -groups P-256
refused lm-8 "TLS 1.3 ChaCha20-Poly1305 only" svid-traefik -tls1_3 -ciphersuites TLS_CHACHA20_POLY1305_SHA256 -groups P-256
refused lm-9 "TLS 1.2 ChaCha20-Poly1305 only" svid-traefik -tls1_2 -cipher ECDHE-ECDSA-CHACHA20-POLY1305
refused lm-10 "X25519 only" svid-traefik -tls1_3 -ciphersuites TLS_AES_256_GCM_SHA384 -groups X25519

# --- groups, with a Go client in FIPS mode presenting Traefik's SVID ----------
GROUPS_OUT="$(docker run --rm --network "$NET" -v "$WORK/bin:/b:ro" -v "$WORK/svid-traefik:/svid:ro" \
    -e GODEBUG=fips140=only -e DOOR_ID="$DOOR_ID" "$GO_IMAGE" sh -c '
        for offer in X25519MLKEM768 SecP256r1MLKEM768,CurveP256 CurveP384; do
            printf "%s " "$offer"
            /b/tlsgroup -bundle /svid/bundle.0.pem -id "$DOOR_ID" -cert /svid/svid.0.pem -key /svid/svid.0.key \
                -groups "$offer" o2p-real:4443
        done' 2>&1)" || true
group_of() { printf '%s\n' "$GROUPS_OUT" | awk -v o="$1" '$1 == o { $1 = ""; sub(/^ /, ""); print; exit }'; }
got="$(group_of X25519MLKEM768)"
case "$got" in
    error*) pass "refused: lm-11 the door's 4443: a FIPS client offering only X25519MLKEM768 is refused (${got#error })" ;;
    *) fail "refused: lm-11 the door's 4443: a FIPS client offering only X25519MLKEM768 ended on '${got}', expected refused" ;;
esac

# --- the door's own paths through Traefik, with no session -------------------
nosession() { # <path>: "<status> <location>"
    curl -s -o "$WORK/body" -D "$WORK/head" -w '%{http_code}' -H "Host: $HOST" "http://127.0.0.1:$OP$1" || true
    printf ' %s\n' "$(hdr location < "$WORK/head" | head -1)"
}
got="$(nosession /)"
case "$got" in
    "302 https://issuer/"*) pass "door: lm-16 a request with no session through Traefik is sent to the issuer (HTTP 302)" ;;
    *) fail "door: lm-16 a request with no session through Traefik was not sent to the issuer ($got)" ;;
esac
if [ -n "$DOOR_API_PATH" ]; then
    got="$(nosession "$DOOR_API_PATH")"
    case "$got" in
        "401 "*) pass "door: lm-17 $DOOR_API_PATH with no session answers 401 (api_routes $DOOR_API_ROUTES)" ;;
        *) fail "door: lm-17 $DOOR_API_PATH with no session answered '$got', expected 401" ;;
    esac
fi
if [ -n "$DOOR_SKIP_AUTH_PATH" ]; then
    got="$(nosession "$DOOR_SKIP_AUTH_PATH")"
    case "$got" in
        "200 "*) pass "door: lm-18 $DOOR_SKIP_AUTH_PATH with no session answers 200 (skip_auth_routes $DOOR_SKIP_AUTH_ROUTES)" ;;
        *) fail "door: lm-18 $DOOR_SKIP_AUTH_PATH with no session answered '$got', expected 200" ;;
    esac
fi
got="$(curl -s -o /dev/null -w '%{http_code}' --http1.1 --max-time 5 -H "Host: $HOST" -H "Cookie: $SESS" \
    -H 'Connection: Upgrade' -H 'Upgrade: websocket' -H 'Sec-WebSocket-Version: 13' \
    -H 'Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==' "http://127.0.0.1:$OP/ws" || true)"
[ "$got" = 101 ] \
    && pass "door: lm-20 a signed-in websocket upgrade through Traefik and the door's 4443 comes back 101" \
    || fail "door: lm-20 a signed-in websocket upgrade through Traefik and the door's 4443 answered '$got', expected 101"

# --- refused at Traefik: the door with another SPIFFE ID ----------------------
docker rm -f "$TAG-o2p" >/dev/null
door o2p-other || die "the door with the other SVID did not start"
got="$(request /other)"
case "$got" in
    50[0-9]*) pass "refused: lm-12 Traefik refuses a door presenting $OTHER_ID (HTTP ${got%% *})" ;;
    *) fail "refused: lm-12 Traefik accepted a door presenting $OTHER_ID ($got)" ;;
esac

# --- group ------------------------------------------------------------------
offered="$(list offered)"
hrr="$(printf '%s' "$tap" | sed -n 's/.*"hrr":\([a-z]*\).*/\1/p')"
if [ "$(field group)" = SecP256r1MLKEM768 ] && [ "$hrr" = true ]; then
    pass "group: lm-13 Traefik's handshake ended on SecP256r1MLKEM768 after one HelloRetryRequest (offered $offered)"
else
    fail "group: lm-13 Traefik's handshake ended on '$(field group)' (hrr ${hrr:-?}, offered ${offered:-?})"
fi
got="$(group_of SecP256r1MLKEM768,CurveP256)"
[ "$got" = SecP256r1MLKEM768 ] \
    && pass "group: lm-14 a FIPS client offering SecP256r1MLKEM768 first ends on it" \
    || fail "group: lm-14 a FIPS client offering SecP256r1MLKEM768 first ended on '${got}'"
got="$(group_of CurveP384)"
[ "$got" = CurveP384 ] \
    && pass "group: lm-15 a FIPS client offering only P-384 ends on it (classical floor)" \
    || fail "group: lm-15 a FIPS client offering only P-384 ended on '${got}', expected CurveP384"

# --- rollback: the route rendered with the switch off ------------------------
if [ -n "$ROUTE_FILE_OFF" ]; then
    # The tap now relays 4180 under the door's name; Traefik's file provider
    # picks the replaced file up on its own.
    docker rm -f "$TAG-tap" >/dev/null
    docker run -d --name "$TAG-tap" --network "$NET" --network-alias "$DOOR_HOST" -v "$WORK/bin:/b:ro" \
        "$GO_IMAGE" /b/hoptap -listen :4180 -to o2p-real:4180 >/dev/null
    cp "$WORK/etc/dynamic-off.yml" "$WORK/traefik/.dynamic.yml.new"
    chmod 0644 "$WORK/traefik/.dynamic.yml.new"
    mv "$WORK/traefik/.dynamic.yml.new" "$WORK/traefik/dynamic.yml"
    rolled() { [ "$(request /rollback)" = "200 probe-upstream /rollback" ]; }
    if wait_for 30 rolled; then
        plain="$(docker logs "$TAG-tap" 2>/dev/null | grep -c '"tls":false' || true)"
        if [ "${plain:-0}" -gt 0 ]; then
            pass "rollback: lm-19 with the switch off Traefik reaches the service through the door's 4180 over plain HTTP"
        else
            fail "rollback: lm-19 the request reached the service but the tap saw no plain connection to 4180"
        fi
    else
        fail "rollback: lm-19 with the switch off Traefik did not reach the service through the door's 4180 ($(request /rollback))"
    fi
fi

if [ "$FAILS" -ne 0 ]; then
    echo "--- FIPS client output"
    printf '%s\n' "$GROUPS_OUT" | tail -10
fi
[ "$FAILS" -eq 0 ] || exit 1
