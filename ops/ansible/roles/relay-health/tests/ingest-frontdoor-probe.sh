#!/usr/bin/env bash
# ingest-frontdoor-probe.sh: the front door to relay-metrics-ingest over mutual
# TLS with SPIFFE certificates (ADR 1302 decisions 2 and 10; design
# validated-encryption-every-hop.md section 1 row 7, section 2).
#
# It starts a SPIRE server and agent, relay-metrics-ingest with its front-door
# listener as the relay-health role's mutual-TLS overlay configures it, and
# Traefik with the SPIFFE serversTransport that traefik-acme/mgmt-dynamic.yml.j2
# renders with traefik_backend_mtls and relay_metrics_ingest_frontdoor_tls_enabled
# on. The ingest's three publishers then post through Traefik: metrics-publish.sh
# (a relay), host-net-publish.sh (a site host) and zenoh-health-probe.sh (the
# site's router). Traefik takes its SVID from the agent's Workload API
# (spiffe://<td>/traefik, selector unix:uid:0); the ingest reads SVID files, as
# its spiffe-helper writes them on a goatnet. Traefik's entrypoint here is plain
# HTTP: this probe measures the hop behind the front door. A relay on the TLS
# path in front of the ingest (hellogroup.py) records the cipher suite and group
# of each of Traefik's handshakes with it.
#
# Parts, in the order of the shared probe format:
#   module    N/A: the ingest is Python on the image's OpenSSL; the validated
#             module for it is designed (row 8)
#   approved  TLS 1.3 AES-256-GCM over P-256 with Traefik's SVID; each publisher's post
#             reaching the ingest through Traefik's SPIFFE transport and stored
#   refused   TLS 1.3 ChaCha20 only; TLS 1.2 ChaCha20 only; X25519 only;
#             X25519MLKEM768 only (ADR 1305 decision 1); no client certificate;
#             a valid SVID that is not Traefik's
#   group     a FIPS Go client offering SecP256r1MLKEM768 first ends on it;
#             Traefik's own handshakes with the ingest end on SecP256r1MLKEM768
#             after one HelloRetryRequest each (Traefik offers X25519MLKEM768
#             first and its SPIFFE transport takes no group list)
#
# Usage: ingest-frontdoor-probe.sh [--control] TRAEFIK_IMAGE SPIRE_SERVER_IMAGE SPIRE_AGENT_IMAGE
#   --control  the ingest also admits a second SPIFFE ID and accepts
#              X25519MLKEM768 and X25519: the refusals "X25519 only",
#              "X25519MLKEM768 only" and "a valid SVID that is not Traefik's" and
#              the group of Traefik's handshakes must fail, and nothing else.
# Needs: docker, openssl 3 on the host. Bash 3.2. Exit 0 when every part
# passes, 1 on a failed part, 2 on bad arguments.
set -euo pipefail

usage() { echo "usage: ingest-frontdoor-probe.sh [--control] TRAEFIK_IMAGE SPIRE_SERVER_IMAGE SPIRE_AGENT_IMAGE" >&2; exit 2; }
CONTROL=""
if [ "${1:-}" = "--control" ]; then CONTROL=1; shift; fi
[ "$#" -eq 3 ] || usage
TRAEFIK_IMAGE="$1"; SERVER_IMAGE="$2"; AGENT_IMAGE="$3"

HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../../../../.." && pwd)"
HEALTH="$REPO/ops/relay/health"
TLSGROUP="$REPO/ops/ansible/roles/traefik/tests/backend-mtls/tlsgroup"
PG_IMAGE="${PG_IMAGE:-postgres:16.4@sha256:e62fbf9d3e2b49816a32c400ed2dba83e3b361e6833e624024309c35d334b412}"
# The ingest's image is the compose overlay's default pin.
INGEST_IMAGE="${INGEST_IMAGE:-$(sed -n 's/^ *image: \${RELAY_METRICS_INGEST_IMAGE:-\([^}]*\)}$/\1/p' \
    "$REPO/ops/compose/mgmt-host/docker-compose.relay-health.yml")}"
# Go, bash, curl and python3: the Go build image of goat-id-console, which also
# runs the publishers.
GO_IMAGE="${GO_IMAGE:-$(sed -n 's/^FROM \(golang:[^ ]*\) AS build$/\1/p' "$REPO/ops/goat-id-console/Dockerfile")}"
[ -n "$INGEST_IMAGE" ] || { echo "FATAL no ingest image in docker-compose.relay-health.yml" >&2; exit 2; }
[ -n "$GO_IMAGE" ] || { echo "FATAL no build image in ops/goat-id-console/Dockerfile" >&2; exit 2; }
MODULE="v1.0.0-c2097c7c"

TD="zagros.example"
TRAEFIK_ID="spiffe://$TD/traefik"
INGEST_ID="spiffe://$TD/relay-metrics-ingest"
OTHER_ID="spiffe://$TD/oauth2-proxy-ext-probe"
SERVER_SOCK="/tmp/spire-server/private/api.sock"
AGENT_SOCK_DIR="/run/spire/sockets"

TAG="ingest-frontdoor-probe-$$"
WORK="$(mktemp -d)"
NET="$TAG"
FAILS=0
PROBE="ingest-frontdoor-probe"

pass() { printf 'PASS  %s\n' "$*"; }
fail() { printf 'FAIL  %s\n' "$*"; FAILS=$((FAILS + 1)); }
na() { printf 'N/A   %s\n' "$*"; }
die() { printf 'FAIL  setup: %s\n' "$*"; FAILS=$((FAILS + 1)); exit 1; }

cleanup() {
    rc=$?
    if [ "$rc" -ne 0 ] || [ "$FAILS" -ne 0 ]; then
        for c in server agent ingest hello traefik; do
            docker inspect "$TAG-$c" >/dev/null 2>&1 || continue
            echo "--- last log lines: $c"
            docker logs --tail 30 "$TAG-$c" 2>&1 | grep -v -i -E 'password|secret|token' || true
        done
    fi
    docker rm -f "$TAG-traefik" "$TAG-hello" "$TAG-ingest" "$TAG-agent" "$TAG-server" "$TAG-pg" >/dev/null 2>&1 || true
    docker network rm "$NET" >/dev/null 2>&1 || true
    # The ingest writes its files as root.
    docker run --rm -v "$WORK:/w" --entrypoint sh "$PG_IMAGE" -c 'rm -rf /w/ingest' >/dev/null 2>&1 || true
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
mkdir -p "$WORK/server" "$WORK/agent" "$WORK/sock" "$WORK/svid-ingest" "$WORK/svid-traefik" \
    "$WORK/svid-other" "$WORK/traefik" "$WORK/ingest" "$WORK/conf"
# zenoh-health-probe.sh reads the router through the docker CLI; the shim
# answers as docker does for an absent container, the state the script reports
# when the router is down.
mkdir -p "$WORK/shim"
printf '#!/bin/sh\necho "Error: No such object: $2" >&2\nexit 1\n' > "$WORK/shim/docker"
chmod 0755 "$WORK/shim" "$WORK/shim/docker"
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
# Traefik as mgmt-dynamic.yml.j2 renders the ingest's three routers and its
# service with both switches on, behind one plain entrypoint (no Host rule, no
# certificate resolver, no source allowlist: those are the front door's, not
# this hop's). The service dials hellogroup.py, which relays to the ingest.
cat > "$WORK/traefik/dynamic.yml" <<EOF
http:
  routers:
    relay-metrics-ingest:
      entryPoints: [web]
      rule: "PathPrefix(\`/relay-metrics-ingest\`)"
      service: relay-metrics-ingest
    host-net-ingest:
      entryPoints: [web]
      rule: "PathPrefix(\`/host-net-ingest\`)"
      service: relay-metrics-ingest
    zenoh-health-ingest:
      entryPoints: [web]
      rule: "PathPrefix(\`/zenoh-health-ingest\`)"
      service: relay-metrics-ingest
  services:
    relay-metrics-ingest:
      loadBalancer:
        servers:
          - url: "https://relay-metrics-ingest:8443"
        serversTransport: spiffe-relay-metrics-ingest
  serversTransports:
    spiffe-relay-metrics-ingest:
      spiffe:
        ids:
          - "$INGEST_ID"
EOF
ALLOWED="$TRAEFIK_ID"
cp "$HEALTH/relay-metrics-ingest-openssl.cnf" "$WORK/conf/openssl.cnf"
if [ -n "$CONTROL" ]; then
    ALLOWED="$TRAEFIK_ID,$OTHER_ID"
    sed 's/^Groups = .*/Groups = SecP256r1MLKEM768:X25519MLKEM768:X25519:P-256/' \
        "$HEALTH/relay-metrics-ingest-openssl.cnf" > "$WORK/conf/openssl.cnf"
    grep -q '^Groups = .*:X25519MLKEM768:X25519:' "$WORK/conf/openssl.cnf" || die "control: could not add X25519MLKEM768 and X25519 to the OpenSSL config"
fi
chmod 0755 "$WORK" "$WORK"/server "$WORK"/agent "$WORK"/traefik "$WORK"/sock "$WORK"/conf
chmod 0644 "$WORK"/server/server.conf "$WORK"/agent/agent.conf "$WORK"/traefik/dynamic.yml "$WORK"/conf/openssl.cnf
chmod 0777 "$WORK"/svid-ingest "$WORK"/svid-traefik "$WORK"/svid-other "$WORK"/ingest

POSTGRES_PASSWORD="$(openssl rand -hex 16)"
SPIRE_DB_PASSWORD="$POSTGRES_PASSWORD"
INGEST_TOKEN="$(openssl rand -hex 16)"
export POSTGRES_PASSWORD SPIRE_DB_PASSWORD

# --- bring-up ---------------------------------------------------------------
docker network create "$NET" >/dev/null
docker run -d --name "$TAG-pg" --network "$NET" --network-alias pg -e POSTGRES_PASSWORD "$PG_IMAGE" >/dev/null
wait_for 60 docker exec "$TAG-pg" pg_isready -U postgres -h 127.0.0.1 || die "postgres did not become ready"
docker exec -u postgres "$TAG-pg" psql -q -U postgres -c "CREATE DATABASE spire" >/dev/null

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
    -v "$WORK/svid-ingest:/out/ingest" -v "$WORK/svid-traefik:/out/traefik" -v "$WORK/svid-other:/out/other" \
    "$AGENT_IMAGE" -config /run/spire/config/agent.conf -joinToken "$TOKEN" >/dev/null
wait_for 60 test -S "$WORK/sock/agent.sock" || die "spire-agent opened no Workload API socket"

entry() { # <spiffe id> <uid>
    srv entry create -parentID "spiffe://$TD/spire/agent/join_token/$TOKEN" -spiffeID "$1" \
        -selector "unix:uid:$2" -x509SVIDTTL 3600 >/dev/null || die "entry create $1 failed"
}
entry "$TRAEFIK_ID" 0
entry "$INGEST_ID" 65532
entry "$OTHER_ID" 4242
fetch() { # <uid> <out dir name>
    docker exec -u "$1" "$TAG-agent" /opt/spire/bin/spire-agent api fetch x509 \
        -socketPath "$AGENT_SOCK_DIR/agent.sock" -write "/out/$2" >/dev/null 2>&1
}
wait_for 60 fetch 65532 ingest || die "no SVID for the ingest"
wait_for 30 fetch 0 traefik || die "no SVID for the Traefik identity"
wait_for 30 fetch 4242 other || die "no SVID for the other identity"
# spire-agent writes svid.0.pem, svid.0.key and bundle.0.pem, owned by the
# fetching uid with the key at 0600; the ingest reads the spiffe-helper's
# names, and openssl here reads the keys as the invoking user.
docker run --rm --user 0 -v "$WORK:/w" --entrypoint sh "$PG_IMAGE" -c 'chmod 0644 /w/svid-*/*' \
    || die "could not make the fetched SVIDs readable"
cp "$WORK/svid-ingest/svid.0.pem" "$WORK/svid-ingest/svid.pem"
cp "$WORK/svid-ingest/svid.0.key" "$WORK/svid-ingest/svid-key.pem"
cp "$WORK/svid-ingest/bundle.0.pem" "$WORK/svid-ingest/bundle.pem"

# The ingest as docker-compose.relay-health.yml and the mutual-TLS overlay run it.
docker run -d --name "$TAG-ingest" --network "$NET" --network-alias ingest -p 127.0.0.1::8443 \
    --cap-drop ALL \
    -v "$HEALTH/relay-metrics-ingest.py:/app/relay-metrics-ingest.py:ro" \
    -v "$WORK/conf/openssl.cnf:/app/relay-metrics-ingest-openssl.cnf:ro" \
    -v "$WORK/svid-ingest:/svid:ro" -v "$WORK/ingest:/ingest" \
    -e RELAY_METRICS_BEARER_TOKEN="$INGEST_TOKEN" -e RELAY_METRICS_ALLOWED_NAMES=relay-a \
    -e HOST_NET_ALLOWED_NAMES=host-a -e ZENOH_HEALTH_ALLOWED_NAMES=router-a \
    -e RELAY_METRICS_INGEST_DIR=/ingest -e RELAY_METRICS_LISTEN_PORT=8090 \
    -e OPENSSL_CONF=/app/relay-metrics-ingest-openssl.cnf \
    -e RELAY_METRICS_FRONTDOOR_TLS_ADDR=:8443 -e RELAY_METRICS_FRONTDOOR_TLS_ALLOWED_CLIENT_IDS="$ALLOWED" \
    "$INGEST_IMAGE" python3 /app/relay-metrics-ingest.py >/dev/null
up=""
for _ in $(seq 1 60); do
    if docker logs "$TAG-ingest" 2>&1 | grep -q 'front door listening'; then up=1; break; fi
    [ "$(docker inspect -f '{{.State.Running}}' "$TAG-ingest")" = "true" ] || break
    sleep 1
done
[ -n "$up" ] || die "the ingest did not start its front-door listener"
IP="$(docker port "$TAG-ingest" 8443/tcp | sed -n 's/^127\.0\.0\.1:\([0-9]*\)$/\1/p' | head -1)"
[ -n "$IP" ] || die "no published port for the ingest's front-door listener"

docker run -d --name "$TAG-hello" --network "$NET" --network-alias relay-metrics-ingest \
    -v "$HERE/ingest-frontdoor/hellogroup.py:/hellogroup.py:ro" \
    "$INGEST_IMAGE" python3 -u /hellogroup.py 8443 ingest 8443 >/dev/null

# Traefik runs as root in its image, which is the uid the Traefik entry selects.
# Its entrypoint is :443, where metrics-publish.sh dials (127.0.0.1:443, as a
# relay reaches its own rathole).
docker run -d --name "$TAG-traefik" --network "$NET" \
    -v "$WORK/traefik:/etc/traefik/dynamic:ro" -v "$WORK/sock:$AGENT_SOCK_DIR:ro" \
    "$TRAEFIK_IMAGE" --providers.file.directory=/etc/traefik/dynamic --entrypoints.web.address=:443 \
    --spiffe.workloadAPIAddr="unix://$AGENT_SOCK_DIR/agent.sock" --log.level=INFO >/dev/null

# --- module -----------------------------------------------------------------
ossl="$(docker exec "$TAG-ingest" python3 -c 'import ssl; print(ssl.OPENSSL_VERSION)' 2>/dev/null || true)"
na "module: the ingest's TLS runs on the image's $ossl under Python; the validated module for it is designed (row 8)"

# --- approved and refused, with openssl as the client ----------------------
tls() { # <cert dir or none> <openssl s_client args...>: "ok <cipher> <group>" or "refused <alert>"
    # In TLS 1.3 the server checks the client certificate after the client
    # has finished its handshake, so a refusal of the certificate arrives only
    # as an alert in place of the first reply: a connection counts as accepted
    # only when an HTTP status line comes back.
    dir="$1"; shift
    if [ "$dir" = none ]; then cert=""; else cert="-cert $WORK/$dir/svid.0.pem -key $WORK/$dir/svid.0.key"; fi
    # shellcheck disable=SC2086
    out="$(printf 'GET /healthz HTTP/1.0\r\nHost: relay-metrics-ingest\r\n\r\n' \
        | OPENSSL_CONF=/dev/null openssl s_client -connect "127.0.0.1:$IP" -CAfile "$WORK/bundle.pem" \
            -verify_return_error -ign_eof $cert "$@" 2>&1 || true)"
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
    "ok TLS_AES_256_GCM_SHA384"*) pass "approved: TLS 1.3 TLS_AES_256_GCM_SHA384 over P-256 with Traefik's SVID ($got)" ;;
    *) fail "approved: TLS 1.3 AES-256-GCM over P-256 with Traefik's SVID did not complete ($got)" ;;
esac

# The publishers, each in Traefik's network namespace (as a relay posts to
# its own 127.0.0.1:443), as the root user they run as on their hosts.
publish() { # <script under ops/relay> <env...>: the script's "http=NNN"
    script="$1"; shift
    envs=""
    for kv in "$@"; do envs="$envs -e $kv"; done
    # shellcheck disable=SC2086
    docker run --rm --network "container:$TAG-traefik" -v "$REPO/ops/relay:/relay:ro" -v "$WORK/shim:/shim:ro" \
        -e RELAY_METRICS_BEARER_TOKEN="$INGEST_TOKEN" -e STATE_DIR=/tmp/state $envs \
        --entrypoint bash "$GO_IMAGE" "/relay/$script" 2>&1 | sed -n 's/.* http=\([0-9]*\).*/\1/p' | head -1
}
published() { # <description> <stored file> <script> <env...>
    what="$1"; file="$2"; shift 2
    code="$(publish "$@" || true)"
    if [ "$code" = 204 ] && wait_for 10 test -e "$WORK/ingest/$file"; then
        pass "approved: $what posts through Traefik's SPIFFE transport and the ingest stores it (HTTP $code, $file)"
    else
        fail "approved: $what did not reach the ingest through Traefik (HTTP ${code:-none}, $file)"
    fi
}
# Traefik takes its SVID from the Workload API once it starts; the first
# post retries until Traefik's transport is up.
for _ in $(seq 1 30); do
    [ "$(publish metrics-publish.sh RELAY_NAME=relay-a RELAY_METRICS_INGEST_HOST=mgmt.zagros.example \
        RELAY_METRICS_INGEST_URL=http://mgmt.zagros.example:443/relay-metrics-ingest || true)" = 204 ] && break
    sleep 1
done
published "metrics-publish.sh (a relay)" relay-a.json metrics-publish.sh RELAY_NAME=relay-a \
    RELAY_METRICS_INGEST_HOST=mgmt.zagros.example RELAY_METRICS_INGEST_URL=http://mgmt.zagros.example:443/relay-metrics-ingest
published "host-net-publish.sh (a site host)" host-host-a.json health/host-net-publish.sh HOSTNET_NAME=host-a \
    HOSTNET_GOATNET=zagros HOSTNET_INGEST_URLS=http://127.0.0.1:443/host-net-ingest
published "zenoh-health-probe.sh (the site's router, its container absent)" zenoh-router-a.json health/zenoh-health-probe.sh \
    PATH=/shim:/usr/local/go/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin ZENOH_ROUTER_NAME=router-a ZENOH_ROUTER_CONTAINER=zenoh-router ZENOH_GOATNET=zagros \
    ZENOH_INGEST_URLS=http://127.0.0.1:443/zenoh-health-ingest WEDGE_WATCH_LOG=/tmp/wedge-watch.log

refused() { # <description> <cert dir> <openssl args...>
    what="$1"; dir="$2"; shift 2
    got="$(tls "$dir" "$@")"
    case "$got" in
        refused*) pass "refused: $what (${got#refused })" ;;
        *) fail "refused: $what was accepted ($got)" ;;
    esac
}
# A FIPS Go client (the validated module, as Traefik's validated build runs it)
# offers SecP256r1MLKEM768 first, then X25519MLKEM768 alone.
GROUPS_OUT="$(docker run --rm --network "$NET" -v "$TLSGROUP:/src:ro" \
    -v "$WORK/svid-traefik:/svid:ro" -e GOFIPS140="$MODULE" -e GOTOOLCHAIN=local -e CGO_ENABLED=0 \
    -e INGEST_ID="$INGEST_ID" "$GO_IMAGE" sh -c '
        cd /tmp && go build -trimpath -o /tmp/tlsgroup /src/main.go || exit 3
        go version -m /tmp/tlsgroup | grep -q "GOFIPS140=$GOFIPS140" || { echo "client lacks GOFIPS140"; exit 3; }
        for g in SecP256r1MLKEM768,CurveP256 X25519MLKEM768; do
            printf "%s " "$g"
            GODEBUG=fips140=only /tmp/tlsgroup -bundle /svid/bundle.0.pem -id "$INGEST_ID" \
                -cert /svid/svid.0.pem -key /svid/svid.0.key -groups "$g" ingest:8443
        done' 2>&1)" || true
refused "TLS 1.3 ChaCha20-Poly1305 only" svid-traefik -tls1_3 -ciphersuites TLS_CHACHA20_POLY1305_SHA256 -groups P-256
refused "TLS 1.2 ChaCha20-Poly1305 only" svid-traefik -tls1_2 -cipher ECDHE-ECDSA-CHACHA20-POLY1305
refused "X25519 only" svid-traefik -tls1_3 -ciphersuites TLS_AES_256_GCM_SHA384 -groups X25519
got="$(printf '%s\n' "$GROUPS_OUT" | awk '$1 == "X25519MLKEM768" { $1 = ""; sub(/^ /, ""); print; exit }')"
case "$got" in
    error*) pass "refused: X25519MLKEM768 only, from the FIPS Go client (${got#error })" ;;
    *) fail "refused: X25519MLKEM768 only was accepted (${got:-no answer})"; printf '%s\n' "$GROUPS_OUT" | tail -5 ;;
esac
refused "no client certificate" none -tls1_3 -ciphersuites TLS_AES_256_GCM_SHA384 -groups P-256
refused "a valid SVID that is not Traefik's ($OTHER_ID)" svid-other -tls1_3 -ciphersuites TLS_AES_256_GCM_SHA384 -groups P-256

# --- group ------------------------------------------------------------------
got="$(printf '%s\n' "$GROUPS_OUT" | awk '$1 == "SecP256r1MLKEM768,CurveP256" { print $2; exit }')"
[ "$got" = SecP256r1MLKEM768 ] \
    && pass "group: a FIPS Go client offering SecP256r1MLKEM768 first ends on it" \
    || { fail "group: a FIPS Go client offering SecP256r1MLKEM768 first ended on '${got}'"; printf '%s\n' "$GROUPS_OUT" | tail -5; }

hellos="$(docker logs "$TAG-hello" 2>&1 | grep '^hello ' || true)"
final="$(printf '%s\n' "$hellos" | grep 'hrr=False' | sort | uniq -c | sed 's/^ *//' | tr '\n' ';' | sed 's/;$//')"
nfinal="$(printf '%s\n' "$hellos" | grep -c 'hrr=False' || true)"
nhrr="$(printf '%s\n' "$hellos" | grep -c 'hrr=True' || true)"
if [ -z "$hellos" ]; then
    fail "group: no handshake of Traefik's with the ingest was recorded"
elif printf '%s\n' "$hellos" | grep -v -q -E 'cipher=TLS_AES_(128|256)_GCM_SHA(256|384) '; then
    fail "group: a handshake of Traefik's with the ingest used a cipher other than AES-GCM ($final)"
elif printf '%s\n' "$hellos" | grep 'hrr=False' | grep -v -q ' group=SecP256r1MLKEM768 '; then
    fail "group: a handshake of Traefik's with the ingest ended on a group other than SecP256r1MLKEM768 ($final; $nhrr HelloRetryRequest)"
elif [ "$nhrr" != "$nfinal" ]; then
    fail "group: Traefik's handshakes with the ingest did not each take one HelloRetryRequest ($final; $nhrr HelloRetryRequest)"
else
    pass "group: Traefik's handshakes with the ingest end on SecP256r1MLKEM768 after one HelloRetryRequest each ($final; $nhrr HelloRetryRequest)"
fi
[ "$FAILS" -eq 0 ] || exit 1
