#!/usr/bin/env bash
# upstream-mtls-e2e-probe.sh: the admit door's sign-in (oauth2-proxy-ext-<name>)
# to door-admit over mutual TLS with SPIFFE certificates, both ends as their
# roles render them (ADR 1302 decisions 2 and 4, ADR 1305 decision 1;
# docs/design/validated-encryption-every-hop.md section 1 row 7).
#
# It starts a SPIRE server and agent and takes real SVIDs from them for
# spiffe://<td>/oauth2-proxy-ext-wiki and spiffe://<td>/door-admit-wiki; an OIDC
# issuer in FIPS mode (ops/oauth2-proxy-fips/tests/oidcissuer); door-admit with
# the command the door-admit role renders; and oauth2-proxy with the env file the
# oauth2-proxy-surface role renders for the admit door, both with
# door_admit_mtls on (upstream-mtls-e2e/render.py). Between the two, hoptap
# relays the hop unchanged and reports its handshake. door-admit forwards to a
# plain stand-in service. A person signs in, and the request crosses the hop.
#
# Checks, printed in the shared probe format with an id (e2e-N):
#   module    e2e-1, e2e-2 the oauth2-proxy binary carries GOFIPS140 and runs
#             with GODEBUG=fips140=only; e2e-3, e2e-4 door-admit logs the module
#             enabled and enforced, built with GOFIPS140
#   approved  e2e-5 a signed-in request through oauth2-proxy reaches the service;
#             e2e-6 door-admit admitted it over TLS for the signed-in person;
#             e2e-7 the hop carried TLS 1.3 with AES-GCM; e2e-8 door-admit's
#             listener completes TLS 1.3 AES-256-GCM over P-256 with the door's
#             SVID, its own SVID verified against the SPIRE bundle
#   refused   at door-admit's listener: e2e-9 no client certificate; e2e-10 a
#             valid SVID that is not the door's; e2e-11 TLS 1.3 ChaCha20 only;
#             e2e-12 TLS 1.2 ChaCha20 only; e2e-13 X25519 only; and at the door:
#             e2e-14 door-admit restarted with another SVID is refused (502)
#   group     e2e-15 oauth2-proxy offered SecP256r1MLKEM768 first and no X25519
#             group; e2e-16 the hop ended on SecP256r1MLKEM768 without a
#             HelloRetryRequest
#
# --plain renders both ends with door_admit_mtls off, the negative control:
# only e2e-1 to e2e-5 pass there.
#
# Usage: upstream-mtls-e2e-probe.sh [--plain] O2P_IMAGE DOOR_ADMIT_IMAGE SPIRE_SERVER_IMAGE SPIRE_AGENT_IMAGE
# Needs: docker, openssl 3, curl, python3 with ansible-playbook, jinja2 and
# pyyaml. Bash 3.2. Exit 0 when every check passes, 1 on a failed check, 2 on
# bad arguments.
set -euo pipefail

usage() { echo "usage: upstream-mtls-e2e-probe.sh [--plain] O2P_IMAGE DOOR_ADMIT_IMAGE SPIRE_SERVER_IMAGE SPIRE_AGENT_IMAGE" >&2; exit 2; }
MODE=mtls
if [ "${1:-}" = "--plain" ]; then MODE=plain; shift; fi
[ "$#" -eq 4 ] || usage
O2P_IMAGE="$1"; DOOR_IMAGE="$2"; SERVER_IMAGE="$3"; AGENT_IMAGE="$4"

HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../../../../.." && pwd)"
PG_IMAGE="${PG_IMAGE:-postgres:16.4@sha256:e62fbf9d3e2b49816a32c400ed2dba83e3b361e6833e624024309c35d334b412}"
GO_IMAGE="${GO_IMAGE:-$(sed -n 's/^FROM \(golang:[^ ]*\) AS gobuild$/\1/p' "$REPO/ops/oauth2-proxy-fips/Dockerfile")}"
[ -n "$GO_IMAGE" ] || { echo "FATAL no gobuild image in ops/oauth2-proxy-fips/Dockerfile" >&2; exit 2; }
MODULE="v1.0.0-c2097c7c"

# The render test's door: service wiki on goatnet site zagros-b.
TD="zagros-b.zagros.example.org"
HOST="wiki.$TD"
DOOR_ID="spiffe://$TD/oauth2-proxy-ext-wiki"
ADMIT_ID="spiffe://$TD/door-admit-wiki"
OTHER_ID="spiffe://$TD/door-admit-other"
EMAIL="probe@example.org"
SERVER_SOCK="/tmp/spire-server/private/api.sock"
AGENT_SOCK_DIR="/run/spire/sockets"
if [ "$MODE" = mtls ]; then HOP_PORT=8443; else HOP_PORT=8080; fi

TAG="o2p-upstream-e2e-$$"
WORK="$(mktemp -d)"
NET="$TAG"
FAILS=0
PROBE="upstream-mtls-e2e-probe ($MODE)"

pass() { printf 'PASS  %s\n' "$*"; }
fail() { printf 'FAIL  %s\n' "$*"; FAILS=$((FAILS + 1)); }
die() { printf 'FAIL  setup: %s\n' "$*"; FAILS=$((FAILS + 1)); exit 1; }

cleanup() {
    rc=$?
    if [ "$rc" -ne 0 ] || [ "$FAILS" -ne 0 ]; then
        for c in server agent issuer door-admit tap o2p; do
            docker inspect "$TAG-$c" >/dev/null 2>&1 || continue
            echo "--- last log lines: $c"
            docker logs --tail 30 "$TAG-$c" 2>&1 | grep -v -i -E 'password|secret|token=' || true
        done
    fi
    for c in o2p tap door-admit svc issuer agent server pg; do docker rm -f "$TAG-$c" >/dev/null 2>&1 || true; done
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

# --- both ends as their roles render them -----------------------------------
mkdir -p "$WORK/etc" "$WORK/bin" "$WORK/server" "$WORK/agent" "$WORK/sock" \
    "$WORK/svid-door" "$WORK/svid-admit" "$WORK/svid-other" "$WORK/o2p" "$WORK/admit" "$WORK/admit-other"
python3 "$HERE/upstream-mtls-e2e/render.py" "$WORK/etc" "$MODE" "http://svc:9000" \
    || die "could not render the door's env file and door-admit's command"
grep -q "^OAUTH2_PROXY_UPSTREAMS=$( [ "$MODE" = mtls ] && echo https || echo http )://door-admit-wiki:$HOP_PORT\$" "$WORK/etc/door.env" \
    || die "the rendered env file dials no door-admit-wiki:$HOP_PORT"
CLIENT_ID="$(sed -n 's/^OAUTH2_PROXY_CLIENT_ID=//p' "$WORK/etc/door.env")"
sed -n 's/^OAUTH2_PROXY_CLIENT_SECRET=//p' "$WORK/etc/door.env" | tr -d '\n' > "$WORK/etc/client-secret"
DOOR_ARGS=()
while IFS= read -r a; do DOOR_ARGS+=("$a"); done < "$WORK/etc/door-admit.args"
printf '{"service":"wiki","rule_text":"probe rule","contact":"","admit":{"aff_ids":[],"groups":[],"emails":["%s"]}}\n' \
    "$EMAIL" > "$WORK/etc/rules.json"

# The issuer's web certificate, from a throwaway CA that is not the SPIRE bundle.
openssl ecparam -name prime256v1 -genkey -noout -out "$WORK/ca.key" 2>/dev/null
openssl req -x509 -new -key "$WORK/ca.key" -sha256 -days 1 -subj "/CN=e2e probe CA" -out "$WORK/etc/ca.pem" 2>/dev/null
openssl ecparam -name prime256v1 -genkey -noout -out "$WORK/etc/issuer.key" 2>/dev/null
openssl req -new -key "$WORK/etc/issuer.key" -subj "/CN=issuer" -out "$WORK/issuer.csr" 2>/dev/null
printf 'subjectAltName=DNS:issuer\nextendedKeyUsage=serverAuth\n' > "$WORK/issuer.ext"
openssl x509 -req -in "$WORK/issuer.csr" -CA "$WORK/etc/ca.pem" -CAkey "$WORK/ca.key" -CAcreateserial -days 1 \
    -sha256 -extfile "$WORK/issuer.ext" -out "$WORK/etc/issuer.crt" 2>/dev/null

# --- the issuer and hoptap, built with GOFIPS140 in the oauth2-proxy Go image -
docker run --rm --user "$(id -u):$(id -g)" \
    -v "$REPO/ops/oauth2-proxy-fips/tests/oidcissuer:/src/oidcissuer:ro" -v "$HERE/upstream-mtls-e2e/hoptap:/src/hoptap:ro" \
    -v "$WORK/bin:/out" -e HOME=/tmp -e GOCACHE=/tmp/gocache -e GOFIPS140="$MODULE" -e GOTOOLCHAIN=local -e CGO_ENABLED=0 \
    "$GO_IMAGE" sh -c '
        set -e
        for p in oidcissuer hoptap; do
            go build -trimpath -o "/out/$p" "/src/$p/main.go"
            go version -m "/out/$p" | grep -q "GOFIPS140=$GOFIPS140"
        done' || die "could not build the issuer and hoptap with GOFIPS140=$MODULE"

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
    "$WORK"/o2p "$WORK"/admit "$WORK"/admit-other
chmod 0644 "$WORK"/server/server.conf "$WORK"/agent/agent.conf "$WORK"/etc/*
chmod 0777 "$WORK"/svid-door "$WORK"/svid-admit "$WORK"/svid-other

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
    -v "$WORK/svid-door:/out/door" -v "$WORK/svid-admit:/out/admit" -v "$WORK/svid-other:/out/other" \
    "$AGENT_IMAGE" -config /run/spire/config/agent.conf -joinToken "$TOKEN" >/dev/null
wait_for 60 test -S "$WORK/sock/agent.sock" || die "spire-agent opened no Workload API socket"
entry() { # <spiffe id> <uid>
    srv entry create -parentID "spiffe://$TD/spire/agent/join_token/$TOKEN" -spiffeID "$1" \
        -selector "unix:uid:$2" -x509SVIDTTL 3600 >/dev/null || die "entry create $1 failed"
}
entry "$DOOR_ID" 1001
entry "$ADMIT_ID" 1002
entry "$OTHER_ID" 4242
fetch() { # <uid> <out dir name>
    docker exec -u "$1" "$TAG-agent" /opt/spire/bin/spire-agent api fetch x509 \
        -socketPath "$AGENT_SOCK_DIR/agent.sock" -write "/out/$2" >/dev/null 2>&1
}
wait_for 60 fetch 1001 door || die "no SVID for the door"
wait_for 30 fetch 1002 admit || die "no SVID for door-admit"
wait_for 30 fetch 4242 other || die "no SVID for the other identity"
# spire-agent writes svid.0.pem, svid.0.key and bundle.0.pem, the key at 0600
# for the fetching uid; the images and openssl here read them as other users.
docker run --rm --user 0 -v "$WORK:/w" --entrypoint sh "$PG_IMAGE" -c 'chmod 0644 /w/svid-*/*' \
    || die "could not make the fetched SVIDs readable"
# Each end reads the file names its role mounts: the door's spiffe-helper
# writes svid.pem, svid-key.pem and bundle.pem; door-admit's writes
# door-admit-cert.pem, door-admit-key.pem and spire-bundle.pem.
cp "$WORK/svid-door/svid.0.pem" "$WORK/o2p/svid.pem"
cp "$WORK/svid-door/svid.0.key" "$WORK/o2p/svid-key.pem"
cp "$WORK/svid-door/bundle.0.pem" "$WORK/o2p/bundle.pem"
for pair in "svid-admit admit" "svid-other admit-other"; do
    set -- $pair
    cp "$WORK/$1/svid.0.pem" "$WORK/$2/door-admit-cert.pem"
    cp "$WORK/$1/svid.0.key" "$WORK/$2/door-admit-key.pem"
    cp "$WORK/$1/bundle.0.pem" "$WORK/$2/spire-bundle.pem"
done
chmod 0644 "$WORK"/o2p/* "$WORK"/admit/* "$WORK"/admit-other/*

# --- the service, door-admit, the tap, the issuer, the door -----------------
docker run -d --name "$TAG-svc" --network "$NET" --network-alias svc -v "$WORK/bin:/b:ro" \
    "$GO_IMAGE" /b/hoptap -echo :9000 >/dev/null
door_admit() { # <svid dir>: door-admit as the role runs it, with the role's command
    docker run -d --name "$TAG-door-admit" --network "$NET" --network-alias door-admit-real -p 127.0.0.1::8443 \
        --read-only --cap-drop ALL --security-opt no-new-privileges:true --user 65532:65532 \
        -v "$WORK/etc/rules.json:/app/rules.json:ro" -v "$WORK/$1:/svid:ro" \
        "$DOOR_IMAGE" "${DOOR_ARGS[@]}" >/dev/null
    for _ in $(seq 1 30); do
        docker logs "$TAG-door-admit" 2>&1 | grep -q '"msg":"goat FIPS"' && return 0
        [ "$(docker inspect -f '{{.State.Running}}' "$TAG-door-admit")" = "true" ] || return 1
        sleep 1
    done
    return 1
}
door_admit admit || die "door-admit did not start"
# hoptap answers for door-admit-wiki, the name the door dials, and relays to
# door-admit unchanged.
docker run -d --name "$TAG-tap" --network "$NET" --network-alias door-admit-wiki -v "$WORK/bin:/b:ro" \
    "$GO_IMAGE" /b/hoptap -listen ":$HOP_PORT" -to "door-admit-real:$HOP_PORT" >/dev/null
docker run -d --name "$TAG-issuer" --network "$NET" --network-alias issuer -p 127.0.0.1::443 \
    -v "$WORK/etc:/e:ro" -v "$WORK/bin:/b:ro" -e GODEBUG=fips140=only \
    "$GO_IMAGE" /b/oidcissuer -addr :443 -issuer https://issuer -cert /e/issuer.crt -key /e/issuer.key \
    -client-id "$CLIENT_ID" -client-secret-file /e/client-secret -email "$EMAIL" >/dev/null
IP="$(port_of "$TAG-issuer" 443)"
[ -n "$IP" ] || die "no published port for the issuer"
wait_for 60 curl -sf --cacert "$WORK/etc/ca.pem" --connect-to "issuer:443:127.0.0.1:$IP" \
    https://issuer/.well-known/openid-configuration || die "the issuer did not become ready"
# The issuer stands in for the site's Hydra: its URL and CA are the two values
# that differ from the rendered file.
docker run -d --name "$TAG-o2p" --network "$NET" -p 127.0.0.1::4180 \
    -v "$WORK/etc:/etc/probe:ro" -v "$WORK/o2p:/svid:ro" --env-file "$WORK/etc/door.env" \
    -e OAUTH2_PROXY_OIDC_ISSUER_URL=https://issuer -e OAUTH2_PROXY_PROVIDER_CA_FILES=/etc/probe/ca.pem \
    "$O2P_IMAGE" >/dev/null
OP="$(port_of "$TAG-o2p" 4180)"
[ -n "$OP" ] || die "oauth2-proxy did not start (no published port)"
wait_for 60 curl -sf -H "Host: $HOST" "http://127.0.0.1:$OP/ping" || die "oauth2-proxy did not become ready"
DP="$(port_of "$TAG-door-admit" 8443)"

# --- module -----------------------------------------------------------------
bin="$WORK/oauth2-proxy.bin"
docker cp -q "$TAG-o2p:/bin/oauth2-proxy" "$bin"
if grep -a -q -F "$(printf '\tGOFIPS140=%s' "$MODULE")" "$bin"; then
    pass "module: e2e-1 the door's oauth2-proxy binary is built with GOFIPS140=$MODULE"
else
    fail "module: e2e-1 the door's oauth2-proxy binary does not carry GOFIPS140=$MODULE"
fi
rm -f "$bin"
if docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$TAG-o2p" | grep -qx 'GODEBUG=fips140=only'; then
    pass "module: e2e-2 the door's oauth2-proxy runs with GODEBUG=fips140=only"
else
    fail "module: e2e-2 the door's oauth2-proxy does not run with GODEBUG=fips140=only"
fi
line="$(docker logs "$TAG-door-admit" 2>&1 | grep -m1 '"msg":"goat FIPS"' || true)"
if printf '%s' "$line" | grep -q '"fips140_enabled":true' && printf '%s' "$line" | grep -q '"fips140_enforced":true'; then
    pass "module: e2e-3 door-admit runs the Go Cryptographic Module enabled and enforced"
else
    fail "module: e2e-3 door-admit logged no enforced FIPS mode"
fi
printf '%s' "$line" | grep -q "\"gofips140\":\"$MODULE\"" \
    && pass "module: e2e-4 door-admit is built with GOFIPS140=$MODULE" \
    || fail "module: e2e-4 door-admit does not report GOFIPS140=$MODULE"

# --- sign-in, then a request across the hop ----------------------------------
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
    "200 probe-upstream /hello") pass "approved: e2e-5 a signed-in request through the door reaches the service behind door-admit (HTTP 200)" ;;
    *) fail "approved: e2e-5 a signed-in request through the door did not reach the service ($got)" ;;
esac
rec="$(docker logs "$TAG-door-admit" 2>&1 | grep '"path":"/hello"' | tail -1 || true)"
if printf '%s' "$rec" | grep -q '"admitted":true' && printf '%s' "$rec" | grep -q "\"who\":\"$EMAIL\"" \
    && printf '%s' "$rec" | grep -q '"tls":true'; then
    pass "approved: e2e-6 door-admit admitted $EMAIL over TLS (its record: admitted true, tls true)"
else
    fail "approved: e2e-6 door-admit did not admit the person over TLS ($(printf '%s' "$rec" | grep -o -E '"(admitted|who|tls)":[^,}]*' | tr '\n' ' '))"
fi
tap="$(docker logs "$TAG-tap" 2>/dev/null | grep '"tls":true' | tail -1 || true)"
field() { printf '%s' "$tap" | sed -n "s/.*\"$1\":\"\\([^\"]*\\)\".*/\\1/p"; }
list() { printf '%s' "$tap" | sed -n "s/.*\"$1\":\\[\\([^]]*\\)\\].*/\\1/p" | tr -d '"'; }
case "$(field version) $(field cipher)" in
    "TLS 1.3 TLS_AES_"*"_GCM_"*) pass "approved: e2e-7 the hop carried $(field version) $(field cipher)" ;;
    *) fail "approved: e2e-7 the hop carried no TLS 1.3 AES-GCM handshake (${tap:-no TLS connection})" ;;
esac

tls() { # <svid dir or none> <openssl s_client args...>: "ok <cipher> <group>", "refused <alert>" or "noalert <error>"
    # In TLS 1.3 the server checks the client certificate after the client's
    # Finished, so a refusal arrives as an alert in place of the first reply:
    # a connection counts as accepted only when an HTTP status line comes back.
    dir="$1"; shift
    if [ "$dir" = none ]; then cert=""; else cert="-cert $WORK/$dir/svid.0.pem -key $WORK/$dir/svid.0.key"; fi
    if [ -z "$DP" ]; then echo "noalert no published port for door-admit's listener"; return; fi
    # shellcheck disable=SC2086
    out="$(printf 'GET /healthz HTTP/1.0\r\nHost: door-admit-wiki\r\n\r\n' \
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
got="$(tls svid-door -tls1_3 -ciphersuites TLS_AES_256_GCM_SHA384 -groups P-256)"
case "$got" in
    "ok TLS_AES_256_GCM_SHA384"*) pass "approved: e2e-8 door-admit's listener: TLS 1.3 TLS_AES_256_GCM_SHA384 over P-256 with the door's SVID, door-admit's SVID verified against the SPIRE bundle ($got)" ;;
    *) fail "approved: e2e-8 door-admit's listener did not complete TLS 1.3 AES-256-GCM over P-256 with the door's SVID ($got)" ;;
esac

# --- refused ----------------------------------------------------------------
refused() { # <id> <description> <svid dir> <openssl args...>
    id="$1"; what="$2"; dir="$3"; shift 3
    got="$(tls "$dir" "$@")"
    case "$got" in
        refused*) pass "refused: $id door-admit's listener: $what (${got#refused })" ;;
        *) fail "refused: $id door-admit's listener: $what was not refused with an alert ($got)" ;;
    esac
}
refused e2e-9 "no client certificate" none -tls1_3 -ciphersuites TLS_AES_256_GCM_SHA384 -groups P-256
refused e2e-10 "a valid SVID that is not the door's ($OTHER_ID)" svid-other -tls1_3 -ciphersuites TLS_AES_256_GCM_SHA384 -groups P-256
refused e2e-11 "TLS 1.3 ChaCha20-Poly1305 only" svid-door -tls1_3 -ciphersuites TLS_CHACHA20_POLY1305_SHA256 -groups P-256
refused e2e-12 "TLS 1.2 ChaCha20-Poly1305 only" svid-door -tls1_2 -cipher ECDHE-ECDSA-CHACHA20-POLY1305
refused e2e-13 "X25519 only" svid-door -tls1_3 -ciphersuites TLS_AES_256_GCM_SHA384 -groups X25519

# --- refused at the door: door-admit with another SPIFFE ID ------------------
docker rm -f "$TAG-door-admit" >/dev/null
door_admit admit-other || die "door-admit with the other SVID did not start"
got="$(request /other)"
case "$got" in
    502*) pass "refused: e2e-14 the door refuses an upstream presenting $OTHER_ID (HTTP 502)" ;;
    *) fail "refused: e2e-14 the door accepted an upstream presenting $OTHER_ID ($got)" ;;
esac

# --- group, read from the tap -----------------------------------------------
offered="$(list offered)"
case ",$offered," in
    ,SecP256r1MLKEM768,*X25519*) fail "group: e2e-15 the door offered an X25519 group ($offered)" ;;
    ,SecP256r1MLKEM768,*) pass "group: e2e-15 the door offered SecP256r1MLKEM768 first and no X25519 group ($offered)" ;;
    *) fail "group: e2e-15 the door did not offer SecP256r1MLKEM768 first (${offered:-no TLS ClientHello})" ;;
esac
hrr="$(printf '%s' "$tap" | sed -n 's/.*"hrr":\([a-z]*\).*/\1/p')"
if [ "$(field group)" = SecP256r1MLKEM768 ] && [ "$hrr" = false ]; then
    pass "group: e2e-16 the hop ended on SecP256r1MLKEM768 without a HelloRetryRequest"
else
    fail "group: e2e-16 the hop ended on '$(field group)' (hrr ${hrr:-?})"
fi

[ "$FAILS" -eq 0 ] || exit 1
