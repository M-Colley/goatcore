#!/usr/bin/env bash
# Probe for the SPIRE images built on the Go Cryptographic Module (rows 6 and 8
# of docs/design/validated-encryption-every-hop.md, probe spec in its section 2).
#
# Usage: ops/spire-fips/tests/probe.sh <spire-server-image> <spire-agent-image>
#
# It starts a SPIRE server (Postgres datastore, disk key manager, join_token
# node attestor, trust domain zagros.example) and proves, against the running
# containers:
#   1. The module. Each binary was built with GOFIPS140=v1.0.0-c2097c7c (the
#      snapshot CMVP certificate 5247 covers), and each container's process
#      runs the module in approved mode: the server with GODEBUG=fips140=on,
#      the agent with GODEBUG=fips140=only (the server stops under `only`;
#      see the Dockerfile).
#   2. The agent API port accepts an approved handshake: TLS 1.3 with
#      TLS_AES_256_GCM_SHA384 over ECDHE P-256 connects, and the server's
#      X.509-SVID verifies against the trust domain's bundle.
#   3. The port refuses what it must. TLS 1.3 offering only
#      TLS_CHACHA20_POLY1305_SHA256, TLS 1.2 offering only
#      ECDHE-ECDSA-CHACHA20-POLY1305, and key exchange offering only X25519
#      are each refused. A Go TLS server outside approved mode accepts all
#      three, so the refusal is the module enforcing approved mode at runtime.
#   4. The key-exchange group (ADR 1305 decision 7), on both of the
#      server's TLS listeners: the agent API port and the federation bundle
#      endpoint (https_spiffe profile). A TLS client in FIPS mode
#      (tests/tlsgroup, built with GOFIPS140 and run with GODEBUG=fips140=only
#      in the Dockerfile's Go image) connects four times to each: offering
#      SecP256r1MLKEM768 first, it ends on SecP256r1MLKEM768 (decision 5,
#      step 1); offering X25519MLKEM768 first and SecP256r1MLKEM768 second, it
#      ends on SecP256r1MLKEM768, the server's choice; offering
#      X25519MLKEM768 alone, it is refused (server-tls-groups.patch leaves
#      X25519MLKEM768 out of both listeners' lists); offering P-256 only, it
#      ends on P-256.
#   5. SPIRE works end to end in that mode. An agent from the agent image
#      attests with a join token, and then fetches an X.509-SVID for a
#      registered workload over its Workload API, which the agent obtains
#      from the server over mutual TLS with its own SVID. An agent from the
#      upstream image the goatnets run today (UPSTREAM_AGENT_IMAGE; empty
#      skips it) still attests to this server. Each agent reaches the server
#      through tests/tlsrelay, which copies the bytes untouched and reads the
#      group from the server's ServerHello: the agent from the agent image,
#      with Go's default FIPS list, ends on SecP256r1MLKEM768; the upstream
#      agent ends on P-256.
#
# Needs: docker, openssl. Runs on bash 3.2.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"

SERVER_IMAGE="${1:?usage: probe.sh <spire-server-image> <spire-agent-image>}"
AGENT_IMAGE="${2:?usage: probe.sh <spire-server-image> <spire-agent-image>}"
PG_IMAGE="${PG_IMAGE:-postgres:16.4@sha256:e62fbf9d3e2b49816a32c400ed2dba83e3b361e6833e624024309c35d334b412}"
UPSTREAM_AGENT_IMAGE="${UPSTREAM_AGENT_IMAGE-ghcr.io/spiffe/spire-agent:1.11.2@sha256:7561ee91bfe07812f335d5b9e564bbb2ab77ef601558898a23177f692db15fc1}"
MODULE="v1.0.0-c2097c7c"
# The FIPS client is built in the same Go image as the SPIRE binaries.
GO_IMAGE="${GO_IMAGE:-$(sed -n 's/^FROM \(golang:[^ ]*\) AS gobuild$/\1/p' "$HERE/../Dockerfile")}"
[ -n "$GO_IMAGE" ] || { echo "FATAL no gobuild image in $HERE/../Dockerfile"; exit 1; }

SP="${SPIRE_SERVER_PORT:-28081}"
TD="zagros.example"
SERVER_ID="spiffe://$TD/spire/server"
SERVER_SOCK="/tmp/spire-server/private/api.sock"
AGENT_SOCK="/tmp/spire-agent/public/api.sock"

TAG="spire-fips-probe-$$"
WORK="$(mktemp -d)"
NET="$TAG"
FAILS=0

pass() { printf 'PASS  %s\n' "$*"; }
fail() { printf 'FAIL  %s\n' "$*"; FAILS=$((FAILS + 1)); }
die() { printf 'FATAL %s\n' "$*"; exit 1; }

cleanup() {
    rc=$?
    if [ "$rc" -ne 0 ] || [ "$FAILS" -ne 0 ]; then
        for c in server relay agent upstream-agent; do
            docker inspect "$TAG-$c" >/dev/null 2>&1 || continue
            echo "--- last log lines: $c"
            docker logs --tail 40 "$TAG-$c" 2>&1 || true
        done
    fi
    docker rm -f "$TAG-upstream-agent" "$TAG-agent" "$TAG-relay" "$TAG-server" "$TAG-pg" >/dev/null 2>&1 || true
    docker network rm "$NET" >/dev/null 2>&1 || true
    rm -rf "$WORK"
}
trap cleanup EXIT

srv() { docker exec "$TAG-server" /opt/spire/bin/spire-server "$@" -socketPath "$SERVER_SOCK"; }

# --- configuration ----------------------------------------------------------
mkdir -p "$WORK/server" "$WORK/agent"
cat > "$WORK/server/server.conf" <<EOF
server {
  bind_address = "0.0.0.0"
  bind_port    = "8081"
  socket_path  = "$SERVER_SOCK"
  trust_domain = "$TD"
  data_dir     = "/opt/spire/data/server"
  log_level    = "INFO"
  ca_key_type  = "ec-p256"
  federation {
    bundle_endpoint {
      address = "0.0.0.0"
      port    = 8443
    }
  }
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
  server_address    = "127.0.0.1"
  server_port       = "8081"
  socket_path       = "$AGENT_SOCK"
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
chmod 0755 "$WORK/server" "$WORK/agent"
chmod 0644 "$WORK/server/server.conf" "$WORK/agent/agent.conf"

SPIRE_DB_PASSWORD="$(openssl rand -hex 16)"
POSTGRES_PASSWORD="$SPIRE_DB_PASSWORD"
export SPIRE_DB_PASSWORD POSTGRES_PASSWORD

# --- bring-up ---------------------------------------------------------------
docker network create "$NET" >/dev/null
docker run -d --name "$TAG-pg" --network "$NET" --network-alias pg \
    -e POSTGRES_PASSWORD "$PG_IMAGE" >/dev/null
i=0
until docker exec "$TAG-pg" pg_isready -U postgres -h 127.0.0.1 >/dev/null 2>&1; do
    i=$((i + 1)); [ "$i" -lt 60 ] || die "postgres did not become ready"; sleep 1
done
docker exec -u postgres "$TAG-pg" psql -q -U postgres -c "CREATE DATABASE spire" >/dev/null

# The datastore password reaches the server from this script's environment by
# name and is expanded into server.conf by -expandEnv, as the spire role does.
docker run -d --name "$TAG-server" --network "$NET" --network-alias spire-server \
    -p "127.0.0.1:${SP}:8081" -e SPIRE_DB_PASSWORD \
    -v "$WORK/server:/run/spire/config:ro" \
    --tmpfs /opt/spire/data/server:uid=1000,gid=1000,mode=0700 \
    "$SERVER_IMAGE" -config /run/spire/config/server.conf -expandEnv >/dev/null
i=0
until docker exec "$TAG-server" /opt/spire/bin/spire-server healthcheck -socketPath "$SERVER_SOCK" >/dev/null 2>&1; do
    i=$((i + 1)); [ "$i" -lt 90 ] || die "spire-server did not become healthy"; sleep 1
done
pass "spire-server healthy on the Postgres datastore"

srv bundle show > "$WORK/agent/bundle.pem"
chmod 0644 "$WORK/agent/bundle.pem"
grep -q 'BEGIN CERTIFICATE' "$WORK/agent/bundle.pem" || die "spire-server bundle show returned no certificate"

# --- 1. the module ----------------------------------------------------------
module_check() { # <container> <binary path> <name> <fips140 mode>
    bin="$WORK/$3.bin"
    docker cp -q "$1:$2" "$bin"
    if grep -a -q -F "$(printf '\tGOFIPS140=%s' "$MODULE")" "$bin"; then
        pass "$3 binary built with GOFIPS140=$MODULE"
    else
        fail "$3 binary does not carry GOFIPS140=$MODULE"
    fi
    rm -f "$bin"
    # The image has no shell to read /proc/1/environ; the container's
    # configured environment is the one its entrypoint process starts with.
    if docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$1" | grep -qx "GODEBUG=fips140=$4"; then
        pass "$3 process runs with GODEBUG=fips140=$4"
    else
        fail "$3 process does not run with GODEBUG=fips140=$4"
    fi
}
module_check "$TAG-server" /opt/spire/bin/spire-server spire-server on

# --- 2 and 3. the agent API port --------------------------------------------
tls() { # <openssl s_client args...>; prints the negotiated cipher or nothing
    out="$(openssl s_client -connect "127.0.0.1:${SP}" -CAfile "$WORK/agent/bundle.pem" \
        -verify_return_error "$@" </dev/null 2>&1 || true)"
    if printf '%s\n' "$out" | grep -q 'Verify return code: 0 (ok)'; then
        printf '%s\n' "$out" | sed -n 's/.*Cipher is \([A-Z0-9_-]*\).*/\1/p' | grep -v '^0000$' | head -1
    fi
}
got="$(tls -tls1_3 -ciphersuites TLS_AES_256_GCM_SHA384 -groups P-256)"
[ "$got" = "TLS_AES_256_GCM_SHA384" ] \
    && pass "agent API accepts TLS 1.3 AES-256-GCM over P-256, SVID verified against the bundle" \
    || fail "agent API did not complete TLS 1.3 AES-256-GCM over P-256 (got '${got}')"
got="$(tls -tls1_3 -ciphersuites TLS_CHACHA20_POLY1305_SHA256 -groups P-256)"
[ -z "$got" ] && pass "agent API refuses TLS 1.3 ChaCha20-Poly1305" \
    || fail "agent API accepted TLS 1.3 ChaCha20-Poly1305 ($got)"
got="$(tls -tls1_2 -cipher ECDHE-ECDSA-CHACHA20-POLY1305)"
[ -z "$got" ] && pass "agent API refuses TLS 1.2 ChaCha20-Poly1305" \
    || fail "agent API accepted TLS 1.2 ChaCha20-Poly1305 ($got)"
got="$(tls -tls1_3 -ciphersuites TLS_AES_256_GCM_SHA384 -groups X25519)"
[ -z "$got" ] && pass "agent API refuses X25519-only key exchange" \
    || fail "agent API accepted X25519-only key exchange ($got)"

# --- 4. the key-exchange group, on both listeners ----------------------------
OFFERS="SecP256r1MLKEM768,CurveP256 X25519MLKEM768,SecP256r1MLKEM768,CurveP256 X25519MLKEM768 CurveP256"
GROUPS_OUT="$(docker run --rm --network "$NET" \
    -v "$HERE/tlsgroup:/src:ro" -v "$WORK/agent/bundle.pem:/bundle.pem:ro" \
    -e GOFIPS140="$MODULE" -e GOTOOLCHAIN=local -e CGO_ENABLED=0 -e OFFERS="$OFFERS" -e SERVER_ID="$SERVER_ID" \
    "$GO_IMAGE" sh -c '
        go build -trimpath -o /tmp/tlsgroup /src/main.go || exit 3
        go version -m /tmp/tlsgroup | grep -q "GOFIPS140=$GOFIPS140" || { echo "client lacks GOFIPS140"; exit 3; }
        for offer in $OFFERS; do
            GODEBUG=fips140=only /tmp/tlsgroup -bundle /bundle.pem -id "$SERVER_ID" -groups "$offer" \
                agent-api=spire-server:8081 bundle-endpoint=spire-server:8443 | sed "s/^/$offer /"
        done' 2>&1)" || true
group_of() { # <offer> <listener>
    printf '%s\n' "$GROUPS_OUT" | awk -v o="$1" -v l="$2" '$1 == o && $2 == l { $1 = ""; $2 = ""; sub(/^  /, ""); print; exit }'
}
for l in agent-api bundle-endpoint; do
    got="$(group_of SecP256r1MLKEM768,CurveP256 "$l")"
    [ "$got" = "SecP256r1MLKEM768" ] \
        && pass "$l negotiates SecP256r1MLKEM768 with a FIPS client offering it first" \
        || fail "$l with a FIPS client offering SecP256r1MLKEM768 first ended on '${got}'"
    got="$(group_of X25519MLKEM768,SecP256r1MLKEM768,CurveP256 "$l")"
    [ "$got" = "SecP256r1MLKEM768" ] \
        && pass "$l picks SecP256r1MLKEM768 when a FIPS client offers X25519MLKEM768 first" \
        || fail "$l with a FIPS client offering X25519MLKEM768 then SecP256r1MLKEM768 ended on '${got}'"
    got="$(group_of X25519MLKEM768 "$l")"
    case "$got" in
        error*) pass "$l refuses a FIPS client offering X25519MLKEM768 alone" ;;
        *) fail "$l with a FIPS client offering X25519MLKEM768 alone ended on '${got}'" ;;
    esac
    got="$(group_of CurveP256 "$l")"
    [ "$got" = "CurveP256" ] \
        && pass "$l still accepts a FIPS client offering P-256 only" \
        || fail "$l with a FIPS client offering P-256 only ended on '${got}'"
done
if [ "$FAILS" -ne 0 ]; then
    echo "--- FIPS client output"
    printf '%s\n' "$GROUPS_OUT" | tail -20
fi

# --- 5. SPIRE end to end ----------------------------------------------------
token() { srv token generate -spiffeID "$1" | sed -n 's/^Token: //p'; }
attested() { # <token>; true once the server lists the agent that used it
    srv agent list 2>/dev/null | grep -q -F "spiffe://$TD/spire/agent/join_token/$1"
}
agent_run() { # <name> <image> <token> <server port>
    docker run -d --name "$TAG-$1" --network "container:$TAG-server" \
        -v "$WORK/agent:/run/spire/config:ro" --tmpfs /opt/spire/data/agent \
        "$2" -config /run/spire/config/agent.conf -joinToken "$3" -serverPort "$4" >/dev/null
}
wait_for() { # <seconds> <command...>
    n="$1"; shift; i=0
    until "$@"; do i=$((i + 1)); [ "$i" -lt "$n" ] || return 1; sleep 1; done
}

# The relay shares the server's network namespace, as the agents do: agent
# from the agent image on 8082, upstream agent on 8083, both to 8081.
docker run -d --name "$TAG-relay" --network "container:$TAG-server" \
    -v "$HERE/tlsrelay:/src:ro" -e GOTOOLCHAIN=local -e CGO_ENABLED=0 "$GO_IMAGE" sh -c '
        go build -trimpath -o /tmp/tlsrelay /src/main.go &&
        exec /tmp/tlsrelay agent=127.0.0.1:8082=127.0.0.1:8081 upstream-agent=127.0.0.1:8083=127.0.0.1:8081' >/dev/null
relay_up() { [ "$(docker logs "$TAG-relay" 2>/dev/null | grep -c '^listening ')" -eq 2 ]; }
wait_for 120 relay_up || die "tlsrelay did not start"
relay_groups() { # <name>; the distinct groups of that name's connections
    docker logs "$TAG-relay" 2>/dev/null | awk -v n="$1" '$1 == n { $1 = ""; sub(/^ /, ""); print }' | sort -u | tr '\n' ' ' | sed 's/ $//'
}

TOKEN="$(token "spiffe://$TD/node/probe")"
[ -n "$TOKEN" ] || die "spire-server token generate returned no token"
srv entry create -parentID "spiffe://$TD/node/probe" -spiffeID "spiffe://$TD/workload/probe" \
    -selector unix:uid:0 >/dev/null || die "spire-server entry create failed"
agent_run agent "$AGENT_IMAGE" "$TOKEN" 8082
if wait_for 60 attested "$TOKEN"; then
    pass "agent from the agent image attests with a join token"
else
    fail "agent from the agent image did not attest"
fi
module_check "$TAG-agent" /opt/spire/bin/spire-agent spire-agent only

fetch_svid() {
    docker exec "$TAG-agent" /opt/spire/bin/spire-agent api fetch x509 -socketPath "$AGENT_SOCK" 2>/dev/null \
        | grep -q -F "spiffe://$TD/workload/probe"
}
if wait_for 60 fetch_svid; then
    pass "agent issues the registered workload its X.509-SVID over the Workload API"
else
    fail "agent did not issue the registered workload an X.509-SVID"
fi
got="$(relay_groups agent)"
[ "$got" = "SecP256r1MLKEM768" ] \
    && pass "agent from the agent image (Go's default FIPS list) ends on SecP256r1MLKEM768 on every connection" \
    || fail "agent from the agent image ended on '${got}'"

if [ -n "$UPSTREAM_AGENT_IMAGE" ]; then
    TOKEN2="$(token "spiffe://$TD/node/probe-upstream")"
    agent_run upstream-agent "$UPSTREAM_AGENT_IMAGE" "$TOKEN2" 8083
    if wait_for 60 attested "$TOKEN2"; then
        pass "agent from the upstream image ($UPSTREAM_AGENT_IMAGE) attests to this server"
    else
        fail "agent from the upstream image ($UPSTREAM_AGENT_IMAGE) did not attest to this server"
    fi
    got="$(relay_groups upstream-agent)"
    [ "$got" = "CurveP256" ] \
        && pass "agent from the upstream image ends on CurveP256 (no hybrid group in common)" \
        || fail "agent from the upstream image ended on '${got}'"
fi

if [ "$FAILS" -ne 0 ]; then
    echo "spire-fips probe: $FAILS check(s) failed"
    exit 1
fi
echo "spire-fips probe: every check passed"
