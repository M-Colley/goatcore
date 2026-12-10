#!/usr/bin/env bash
# backend-mtls-probe.sh: the front door to goat-id-console over mutual TLS with
# SPIFFE certificates (ADR 1302 decisions 2 and 10; design
# validated-encryption-every-hop.md section 1 row 7, section 2).
#
# It starts a SPIRE server and agent, goat-id-console with its front-door
# listener (FRONTDOOR_TLS_ENABLED) and Traefik with a SPIFFE serversTransport to
# it, as traefik-acme/mgmt-dynamic.yml.j2 renders it with traefik_backend_mtls
# and id_admin_console_frontdoor_tls_enabled on. Traefik takes its SVID from the
# agent's Workload API (spiffe://<td>/traefik, selector unix:uid:0); the console
# reads SVID files, as the spiffe-helper writes them on a goatnet.
#
# Parts, in the order of the shared probe format:
#   module    the console runs the Go Cryptographic Module in FIPS mode (its
#             "goat FIPS" start line)
#   approved  TLS 1.3 AES-256-GCM over P-256 with Traefik's SVID, the console's
#             SVID verified against the SPIRE bundle; and a request through
#             Traefik reaching the console over the SPIFFE transport
#   refused   TLS 1.3 ChaCha20 only; TLS 1.2 ChaCha20 only; X25519 only; no
#             client certificate; a valid SVID that is not Traefik's
#   group     the console accepts SecP256r1MLKEM768, P-256 and P-384 (ADR 1305
#             decision 1): a FIPS client offering SecP256r1MLKEM768 first ends on
#             it; a client with Go's default list (what Traefik's SPIFFE
#             transport offers) ends on SecP256r1MLKEM768 after one
#             HelloRetryRequest; P-384 alone connects; X25519MLKEM768 alone is
#             refused
#
# Usage: backend-mtls-probe.sh CONSOLE_IMAGE TRAEFIK_IMAGE SPIRE_SERVER_IMAGE SPIRE_AGENT_IMAGE
# Needs: docker, openssl 3 on the host. Bash 3.2. Exit 0 when every part
# passes, 1 on a failed part, 2 on bad arguments.
set -euo pipefail

usage() { echo "usage: backend-mtls-probe.sh CONSOLE_IMAGE TRAEFIK_IMAGE SPIRE_SERVER_IMAGE SPIRE_AGENT_IMAGE" >&2; exit 2; }
[ "$#" -eq 4 ] || usage
CONSOLE_IMAGE="$1"; TRAEFIK_IMAGE="$2"; SERVER_IMAGE="$3"; AGENT_IMAGE="$4"

HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../../../../.." && pwd)"
PG_IMAGE="${PG_IMAGE:-postgres:16.4@sha256:e62fbf9d3e2b49816a32c400ed2dba83e3b361e6833e624024309c35d334b412}"
GO_IMAGE="${GO_IMAGE:-$(sed -n 's/^FROM \(golang:[^ ]*\) AS build$/\1/p' "$HERE/../../../../goat-id-console/Dockerfile")}"
[ -n "$GO_IMAGE" ] || { echo "FATAL no build image in ops/goat-id-console/Dockerfile" >&2; exit 2; }
MODULE="v1.0.0-c2097c7c"

TD="zagros.example"
TRAEFIK_ID="spiffe://$TD/traefik"
CONSOLE_ID="spiffe://$TD/goat-id-console"
OTHER_ID="spiffe://$TD/onboard-runner"
SERVER_SOCK="/tmp/spire-server/private/api.sock"
AGENT_SOCK_DIR="/run/spire/sockets"

TAG="backend-mtls-probe-$$"
WORK="$(mktemp -d)"
NET="$TAG"
FAILS=0
PROBE="backend-mtls-probe"

pass() { printf 'PASS  %s\n' "$*"; }
fail() { printf 'FAIL  %s\n' "$*"; FAILS=$((FAILS + 1)); }
die() { printf 'FAIL  setup: %s\n' "$*"; FAILS=$((FAILS + 1)); exit 1; }

cleanup() {
    rc=$?
    if [ "$rc" -ne 0 ] || [ "$FAILS" -ne 0 ]; then
        for c in server agent console traefik; do
            docker inspect "$TAG-$c" >/dev/null 2>&1 || continue
            echo "--- last log lines: $c"
            docker logs --tail 30 "$TAG-$c" 2>&1 | grep -v -i -E 'password|secret|token' || true
        done
    fi
    docker rm -f "$TAG-traefik" "$TAG-console" "$TAG-agent" "$TAG-server" "$TAG-pg" >/dev/null 2>&1 || true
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

# --- configuration ----------------------------------------------------------
mkdir -p "$WORK/server" "$WORK/agent" "$WORK/sock" "$WORK/svid-console" "$WORK/svid-traefik" \
    "$WORK/svid-other" "$WORK/traefik"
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
# Traefik as mgmt-dynamic.yml.j2 renders the onboard service with both switches
# on, behind a plain entrypoint: this probe measures the hop behind the front
# door, not the browser's TLS.
cat > "$WORK/traefik/dynamic.yml" <<EOF
http:
  routers:
    console:
      entryPoints: [web]
      rule: "PathPrefix(\`/healthz\`)"
      service: console
  services:
    console:
      loadBalancer:
        servers:
          - url: "https://goat-id-console:8443"
        serversTransport: spiffe-goat-id-console
  serversTransports:
    spiffe-goat-id-console:
      spiffe:
        ids:
          - "$CONSOLE_ID"
EOF
chmod 0755 "$WORK" "$WORK"/server "$WORK"/agent "$WORK"/traefik "$WORK"/sock
chmod 0644 "$WORK"/server/server.conf "$WORK"/agent/agent.conf "$WORK"/traefik/dynamic.yml
chmod 0777 "$WORK"/svid-console "$WORK"/svid-traefik "$WORK"/svid-other

POSTGRES_PASSWORD="$(openssl rand -hex 16)"
SPIRE_DB_PASSWORD="$POSTGRES_PASSWORD"
export POSTGRES_PASSWORD SPIRE_DB_PASSWORD

# --- bring-up ---------------------------------------------------------------
docker network create "$NET" >/dev/null
docker run -d --name "$TAG-pg" --network "$NET" --network-alias pg -e POSTGRES_PASSWORD "$PG_IMAGE" >/dev/null
wait_for 60 docker exec "$TAG-pg" pg_isready -U postgres -h 127.0.0.1 || die "postgres did not become ready"
for db in spire onboard org; do
    docker exec -u postgres "$TAG-pg" psql -q -U postgres -c "CREATE DATABASE $db" >/dev/null
done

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
    -v "$WORK/svid-console:/out/console" -v "$WORK/svid-traefik:/out/traefik" -v "$WORK/svid-other:/out/other" \
    "$AGENT_IMAGE" -config /run/spire/config/agent.conf -joinToken "$TOKEN" >/dev/null
wait_for 60 test -S "$WORK/sock/agent.sock" || die "spire-agent opened no Workload API socket"

entry() { # <spiffe id> <uid>
    srv entry create -parentID "spiffe://$TD/spire/agent/join_token/$TOKEN" -spiffeID "$1" \
        -selector "unix:uid:$2" -x509SVIDTTL 3600 >/dev/null || die "entry create $1 failed"
}
entry "$TRAEFIK_ID" 0
entry "$CONSOLE_ID" 65532
entry "$OTHER_ID" 4242
fetch() { # <uid> <out dir name>
    docker exec -u "$1" "$TAG-agent" /opt/spire/bin/spire-agent api fetch x509 \
        -socketPath "$AGENT_SOCK_DIR/agent.sock" -write "/out/$2" >/dev/null 2>&1
}
wait_for 60 fetch 65532 console || die "no SVID for the console"
wait_for 30 fetch 0 traefik || die "no SVID for the Traefik identity"
wait_for 30 fetch 4242 other || die "no SVID for the other identity"
# spire-agent writes svid.0.pem, svid.0.key and bundle.0.pem, owned by the
# fetching uid with the key at 0600; the console reads the spiffe-helper's
# names, and openssl here reads the keys as the invoking user.
docker run --rm --user 0 -v "$WORK:/w" --entrypoint sh "$PG_IMAGE" -c 'chmod 0644 /w/svid-*/*' \
    || die "could not make the fetched SVIDs readable"
cp "$WORK/svid-console/svid.0.pem" "$WORK/svid-console/goat-id-console-cert.pem"
cp "$WORK/svid-console/svid.0.key" "$WORK/svid-console/goat-id-console-key.pem"
cp "$WORK/svid-console/bundle.0.pem" "$WORK/svid-console/spire-bundle.pem"

docker run -d --name "$TAG-console" --network "$NET" --network-alias goat-id-console -p 127.0.0.1::8443 \
    -v "$WORK/svid-console:/svid:ro" \
    -v "$REPO/ops/permissions/group-permissions.yml:/etc/goat-id-console/group-permissions.yml:ro" \
    -e ONBOARD_DB_DSN="postgres://postgres:${POSTGRES_PASSWORD}@pg:5432/onboard?sslmode=disable" \
    -e ORG_DB_DSN="postgres://postgres:${POSTGRES_PASSWORD}@pg:5432/org?sslmode=disable" \
    -e FRONTDOOR_TLS_ENABLED=true -e FRONTDOOR_TLS_ADDR=:8443 -e FRONTDOOR_TLS_ALLOWED_CLIENT_IDS="$TRAEFIK_ID" \
    "$CONSOLE_IMAGE" >/dev/null
up=""
for _ in $(seq 1 60); do
    if docker logs "$TAG-console" 2>&1 | grep -q '"msg":"front-door mTLS listener"'; then up=1; break; fi
    [ "$(docker inspect -f '{{.State.Running}}' "$TAG-console")" = "true" ] || break
    sleep 1
done
[ -n "$up" ] || die "the console did not start its front-door listener"
CP="$(docker port "$TAG-console" 8443/tcp | sed -n 's/^127\.0\.0\.1:\([0-9]*\)$/\1/p' | head -1)"
[ -n "$CP" ] || die "no published port for the console's front-door listener"

# Traefik runs as root in its image, which is the uid the Traefik entry selects.
docker run -d --name "$TAG-traefik" --network "$NET" -p 127.0.0.1::80 \
    -v "$WORK/traefik:/etc/traefik/dynamic:ro" -v "$WORK/sock:$AGENT_SOCK_DIR:ro" \
    "$TRAEFIK_IMAGE" --providers.file.directory=/etc/traefik/dynamic --entrypoints.web.address=:80 \
    --spiffe.workloadAPIAddr="unix://$AGENT_SOCK_DIR/agent.sock" --log.level=INFO >/dev/null
TP="$(docker port "$TAG-traefik" 80/tcp | sed -n 's/^127\.0\.0\.1:\([0-9]*\)$/\1/p' | head -1)"
[ -n "$TP" ] || die "no published port for Traefik"

# --- module -----------------------------------------------------------------
line="$(docker logs "$TAG-console" 2>&1 | grep -m1 '"msg":"goat FIPS"' || true)"
if printf '%s' "$line" | grep -q '"fips140_enabled":true' && printf '%s' "$line" | grep -q "\"gofips140\":\"$MODULE\""; then
    pass "module: the console runs the Go Cryptographic Module in FIPS mode ($(printf '%s' "$line" | grep -o '"fips140_enforced":[a-z]*'), gofips140 $MODULE)"
else
    fail "module: the console logged no FIPS mode with gofips140 $MODULE"
fi

# --- approved and refused, with openssl as the client ----------------------
tls() { # <cert dir or none> <openssl s_client args...>: "ok <cipher> <group>" or "refused <alert>"
    # In TLS 1.3 the server checks the client certificate after the client
    # has finished its handshake, so a refusal of the certificate arrives only
    # as an alert in place of the first reply: a connection counts as accepted
    # only when an HTTP status line comes back.
    dir="$1"; shift
    if [ "$dir" = none ]; then cert=""; else cert="-cert $WORK/$dir/svid.0.pem -key $WORK/$dir/svid.0.key"; fi
    # shellcheck disable=SC2086
    out="$(printf 'GET /healthz HTTP/1.0\r\nHost: goat-id-console\r\n\r\n' \
        | openssl s_client -connect "127.0.0.1:$CP" -CAfile "$WORK/bundle.pem" -verify_return_error -ign_eof \
        $cert "$@" 2>&1 || true)"
    if printf '%s\n' "$out" | grep -q 'Verify return code: 0 (ok)' \
        && printf '%s\n' "$out" | grep -q -E 'HTTP/1\.[01] [0-9]{3}'; then
        printf 'ok %s %s\n' "$(printf '%s\n' "$out" | sed -n 's/.*Cipher is \([A-Z0-9_-]*\).*/\1/p' | grep -v '^0000$' | head -1)" \
            "$(printf '%s\n' "$out" | sed -n 's/^Negotiated TLS1.3 group: \(.*\)$/\1/p;s/^Server Temp Key: \(.*\)$/\1/p;s/^Peer Temp Key: \(.*\)$/\1/p' | head -1)"
    else
        printf 'refused %s\n' "$(printf '%s\n' "$out" | grep -o -E 'alert [a-z ]+|alert number [0-9]+' | tr '\n' ' ' | sed 's/ $//')"
    fi
}
got="$(tls svid-traefik -tls1_3 -ciphersuites TLS_AES_256_GCM_SHA384 -groups P-256)"
case "$got" in
    "ok TLS_AES_256_GCM_SHA384"*) pass "approved: TLS 1.3 TLS_AES_256_GCM_SHA384 over P-256 with Traefik's SVID, console SVID verified against the SPIRE bundle ($got)" ;;
    *) fail "approved: TLS 1.3 AES-256-GCM over P-256 with Traefik's SVID did not complete ($got)" ;;
esac
code="$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$TP/healthz" || true)"
i=0
while [ "$code" != 200 ] && [ "$i" -lt 30 ]; do
    sleep 1; i=$((i + 1)); code="$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$TP/healthz" || true)"
done
[ "$code" = 200 ] \
    && pass "approved: a request through Traefik reaches the console over the SPIFFE serversTransport (HTTP $code)" \
    || fail "approved: a request through Traefik did not reach the console (HTTP $code)"

refused() { # <description> <cert dir> <openssl args...>
    what="$1"; dir="$2"; shift 2
    got="$(tls "$dir" "$@")"
    case "$got" in
        refused*) pass "refused: $what (${got#refused })" ;;
        *) fail "refused: $what was accepted ($got)" ;;
    esac
}
refused "TLS 1.3 ChaCha20-Poly1305 only" svid-traefik -tls1_3 -ciphersuites TLS_CHACHA20_POLY1305_SHA256 -groups P-256
refused "TLS 1.2 ChaCha20-Poly1305 only" svid-traefik -tls1_2 -cipher ECDHE-ECDSA-CHACHA20-POLY1305
refused "X25519 only" svid-traefik -tls1_3 -ciphersuites TLS_AES_256_GCM_SHA384 -groups X25519
refused "no client certificate" none -tls1_3 -ciphersuites TLS_AES_256_GCM_SHA384 -groups P-256
refused "a valid SVID that is not Traefik's ($OTHER_ID)" svid-other -tls1_3 -ciphersuites TLS_AES_256_GCM_SHA384 -groups P-256

# --- group, with a Go client in FIPS mode -----------------------------------
GROUPS_OUT="$(docker run --rm --network "$NET" -v "$HERE/backend-mtls/tlsgroup:/src:ro" \
    -v "$WORK/svid-traefik:/svid:ro" -e GOFIPS140="$MODULE" -e GOTOOLCHAIN=local -e CGO_ENABLED=0 \
    -e CONSOLE_ID="$CONSOLE_ID" "$GO_IMAGE" sh -c '
        cd /tmp && go build -trimpath -o /tmp/tlsgroup /src/main.go || exit 3
        go version -m /tmp/tlsgroup | grep -q "GOFIPS140=$GOFIPS140" || { echo "client lacks GOFIPS140"; exit 3; }
        for offer in SecP256r1MLKEM768,CurveP256 default CurveP384 X25519MLKEM768; do
            printf "%s " "$offer"
            GODEBUG=fips140=only /tmp/tlsgroup -bundle /svid/bundle.0.pem -id "$CONSOLE_ID" \
                -cert /svid/svid.0.pem -key /svid/svid.0.key -groups "$offer" goat-id-console:8443
        done' 2>&1)" || true
group_of() { printf '%s\n' "$GROUPS_OUT" | awk -v o="$1" '$1 == o { $1 = ""; sub(/^ /, ""); print; exit }'; }
got="$(group_of SecP256r1MLKEM768,CurveP256)"
[ "$got" = SecP256r1MLKEM768 ] \
    && pass "group: a FIPS client offering SecP256r1MLKEM768 first ends on it" \
    || fail "group: a FIPS client offering SecP256r1MLKEM768 first ended on '${got}'"
got="$(group_of default)"
[ "$got" = SecP256r1MLKEM768 ] \
    && pass "group: a FIPS client with Go's default list, which Traefik's SPIFFE transport offers, ends on SecP256r1MLKEM768 after one HelloRetryRequest" \
    || fail "group: a FIPS client with Go's default list ended on '${got}', expected SecP256r1MLKEM768"
got="$(group_of CurveP384)"
[ "$got" = CurveP384 ] \
    && pass "group: a FIPS client offering only P-384 ends on it (classical floor)" \
    || fail "group: a FIPS client offering only P-384 ended on '${got}', expected CurveP384"
got="$(group_of X25519MLKEM768)"
case "$got" in
    error*) pass "group: a FIPS client offering only X25519MLKEM768 is refused (${got})" ;;
    *) fail "group: a FIPS client offering only X25519MLKEM768 ended on '${got}', expected refused" ;;
esac
if [ "$FAILS" -ne 0 ]; then
    echo "--- FIPS client output"
    printf '%s\n' "$GROUPS_OUT" | tail -10
fi
[ "$FAILS" -eq 0 ] || exit 1
