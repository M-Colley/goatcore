#!/usr/bin/env bash
# Probe for the SPIRE images built on the Go Cryptographic Module (rows 6 and 8
# of docs/design/validated-encryption-every-hop.md, probe spec in its section 2).
#
# Usage:
#   ops/spire-fips/tests/probe.sh <spire-server-image> <spire-agent-image>
#   ops/spire-fips/tests/probe.sh --target [--server-container NAME]
#       [--agent-container NAME] [--agent-api HOST:PORT]
#       [--bundle-port PORT | --no-bundle-endpoint]
#
# With two images it starts its own SPIRE server (Postgres datastore, disk key
# manager, join_token node attestor, trust domain zagros.example) and runs
# checks 1 to 5 against it. With --target it starts no SPIRE: it runs checks 1
# to 4 against a SPIRE server already running on this host, in the container
# NAME (default spire-server, the name ops/compose/mgmt-host gives it), and
# check 1 against its agent container if one is named. --agent-api is the
# address of the server's agent API port as this host reaches it (default
# 127.0.0.1:8081, the mgmt-host loopback port). --bundle-port is the federation
# bundle endpoint's port inside the server's network namespace (default 8443);
# --no-bundle-endpoint leaves its checks out, for a server that serves no
# bundle endpoint. The trust domain is read from the server's bundle.
#
# Checks, against the running processes:
#   1. The module, read from each SPIRE process itself (/proc/<pid>, as the
#      user running the probe or through passwordless sudo): the executable
#      the process runs was built with GOFIPS140=v1.0.0-c2097c7c (the snapshot
#      CMVP certificate 5247 covers), and the process environment sets the
#      module's approved mode: the server GODEBUG=fips140=on, the agent
#      GODEBUG=fips140=only (the server stops under `only`; see the
#      Dockerfile).
#   2. The agent API port accepts an approved handshake: TLS 1.3 with
#      TLS_AES_256_GCM_SHA384 over ECDHE P-256 connects, and the server's
#      X.509-SVID verifies against the trust domain's bundle.
#   3. The port refuses what it must. TLS 1.3 offering only
#      TLS_CHACHA20_POLY1305_SHA256, TLS 1.2 offering only
#      ECDHE-ECDSA-CHACHA20-POLY1305, and key exchange offering only X25519
#      are each refused. A Go TLS server outside approved mode accepts all
#      three, so the refusal is the module enforcing approved mode at runtime.
#   4. The key-exchange group (ADR 1341 decision 5), on both of the
#      server's TLS listeners: the agent API port and the federation bundle
#      endpoint (https_spiffe profile), whose list tls-groups.patch sets to
#      SecP384r1MLKEM1024, P-384 and P-256. A TLS client in FIPS mode
#      (tests/tlsgroup, built with GOFIPS140 and run with GODEBUG=fips140=only
#      in the Dockerfile's Go image, in the server's network namespace)
#      connects seven times to each: offering SecP384r1MLKEM1024 first, it ends
#      on SecP384r1MLKEM1024; offering X25519MLKEM768 first and
#      SecP384r1MLKEM1024 second, it ends on SecP384r1MLKEM1024, the server's
#      choice; offering P-256 only, it ends on P-256; offering P-384 only, on
#      P-384; offering X25519MLKEM768, P-521 or SecP256r1MLKEM768 alone, it
#      is refused.
#   5. SPIRE works end to end in that mode. An agent from the agent image
#      attests with a join token, and then fetches an X.509-SVID for a
#      registered workload over its Workload API, which the agent obtains
#      from the server over mutual TLS with its own SVID. An agent from the
#      upstream image the goatnets run today (UPSTREAM_AGENT_IMAGE; empty
#      skips it) still attests to this server. Each agent reaches the server
#      through tests/tlsrelay, which copies the bytes untouched, reads the
#      group from the server's ServerHello and what the agent offers from its
#      ClientHello: the agent from the agent image offers only the cipher
#      suites the module allows in approved mode (AES-GCM) and, in every
#      ClientHello, exactly SecP384r1MLKEM1024, P-384 and P-256 in that order
#      (tls-groups.patch), and ends on SecP384r1MLKEM1024; the upstream agent
#      ends on P-384.
#
# Needs: docker, openssl. Runs on bash 3.2.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"

usage() { sed -n '5,9p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }

MODE=images
SERVER_CONTAINER=spire-server
AGENT_CONTAINER=""
AGENT_API="127.0.0.1:8081"
BUNDLE_PORT=8443
if [ "${1:-}" = "--target" ]; then
    MODE=target
    shift
    while [ "$#" -gt 0 ]; do
        case "$1" in
            --server-container) SERVER_CONTAINER="${2:?}"; shift 2 ;;
            --agent-container) AGENT_CONTAINER="${2:?}"; shift 2 ;;
            --agent-api) AGENT_API="${2:?}"; shift 2 ;;
            --bundle-port) BUNDLE_PORT="${2:?}"; shift 2 ;;
            --no-bundle-endpoint) BUNDLE_PORT=""; shift ;;
            *) usage ;;
        esac
    done
else
    [ "$#" -eq 2 ] || usage
    SERVER_IMAGE="$1"
    AGENT_IMAGE="$2"
fi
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
    if [ "$MODE" = images ] && { [ "$rc" -ne 0 ] || [ "$FAILS" -ne 0 ]; }; then
        for c in server relay agent upstream-agent; do
            docker inspect "$TAG-$c" >/dev/null 2>&1 || continue
            echo "--- last log lines: $c"
            docker logs --tail 40 "$TAG-$c" 2>&1 || true
        done
    fi
    if [ "$MODE" = images ]; then
        docker rm -f "$TAG-upstream-agent" "$TAG-agent" "$TAG-relay" "$TAG-server" "$TAG-pg" >/dev/null 2>&1 || true
        docker network rm "$NET" >/dev/null 2>&1 || true
    fi
    rm -rf "$WORK"
}
trap cleanup EXIT

srv() { docker exec "$SERVER_CONTAINER" /opt/spire/bin/spire-server "$@" -socketPath "$SERVER_SOCK"; }

if [ "$MODE" = images ]; then
    SERVER_CONTAINER="$TAG-server"
    AGENT_API="127.0.0.1:${SP}"
    # --- configuration --------------------------------------------------------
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
else
    docker inspect "$SERVER_CONTAINER" >/dev/null 2>&1 || die "no container $SERVER_CONTAINER on this host"
    mkdir -p "$WORK/agent"
fi

srv bundle show > "$WORK/agent/bundle.pem"
chmod 0755 "$WORK/agent"
chmod 0644 "$WORK/agent/bundle.pem"
grep -q 'BEGIN CERTIFICATE' "$WORK/agent/bundle.pem" || die "spire-server bundle show returned no certificate"
if [ "$MODE" = target ]; then
    # A SPIRE CA certificate names its trust domain as its URI SAN.
    TD="$(openssl x509 -in "$WORK/agent/bundle.pem" -noout -ext subjectAltName 2>/dev/null \
        | sed -n 's|.*URI:spiffe://\([^/, ]*\).*|\1|p' | head -1)"
    [ -n "$TD" ] || die "no spiffe:// URI in the first certificate of the server's bundle"
    SERVER_ID="spiffe://$TD/spire/server"
    echo "target: $SERVER_CONTAINER, trust domain $TD, agent API $AGENT_API, bundle endpoint ${BUNDLE_PORT:-none}"
fi

# --- 1. the module ----------------------------------------------------------
proc_read() { # <pid> <file under /proc/<pid>>; as this user, else passwordless sudo
    cat "/proc/$1/$2" 2>/dev/null || sudo -n cat "/proc/$1/$2" 2>/dev/null
}
module_check() { # <container> <name> <fips140 mode>
    pid="$(docker inspect -f '{{.State.Pid}}' "$1" 2>/dev/null || true)"
    if [ -z "$pid" ] || [ "$pid" = 0 ]; then
        fail "$2: container $1 has no running process"
        return
    fi
    bin="$WORK/$2.bin"
    if proc_read "$pid" exe > "$bin" && [ -s "$bin" ]; then
        if ! grep -a -q -F "$(printf '\tgithub.com/spiffe/spire/cmd/%s' "$2")" "$bin"; then
            fail "$2: the process in $1 (pid $pid) does not run $2"
        elif grep -a -q -F "$(printf '\tGOFIPS140=%s' "$MODULE")" "$bin"; then
            pass "$2 process runs an executable built with GOFIPS140=$MODULE"
        else
            fail "$2 process runs an executable without GOFIPS140=$MODULE"
        fi
    else
        fail "$2: cannot read /proc/$pid/exe (run as root, or with passwordless sudo)"
    fi
    rm -f "$bin"
    env="$(proc_read "$pid" environ | tr '\0' '\n' || true)"
    if [ -z "$env" ]; then
        fail "$2: cannot read /proc/$pid/environ (run as root, or with passwordless sudo)"
    elif printf '%s\n' "$env" | grep -qx "GODEBUG=fips140=$3"; then
        pass "$2 process runs with GODEBUG=fips140=$3"
    else
        fail "$2 process does not run with GODEBUG=fips140=$3 (has: $(printf '%s\n' "$env" | grep '^GODEBUG=' || echo none))"
    fi
}
module_check "$SERVER_CONTAINER" spire-server on

# --- 2 and 3. the agent API port --------------------------------------------
tls() { # <openssl s_client args...>; prints the negotiated cipher or nothing
    out="$(openssl s_client -connect "$AGENT_API" -CAfile "$WORK/agent/bundle.pem" \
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
OFFERS="SecP384r1MLKEM1024,CurveP256 X25519MLKEM768,SecP384r1MLKEM1024,CurveP256 X25519MLKEM768 CurveP256 CurveP384 CurveP521 SecP256r1MLKEM768"
TARGETS="agent-api=127.0.0.1:8081"
LISTENERS="agent-api"
if [ -n "$BUNDLE_PORT" ]; then
    TARGETS="$TARGETS bundle-endpoint=127.0.0.1:$BUNDLE_PORT"
    LISTENERS="$LISTENERS bundle-endpoint"
else
    echo "NOTE  bundle endpoint checks left out (--no-bundle-endpoint)"
fi
GROUPS_OUT="$(docker run --rm --network "container:$SERVER_CONTAINER" \
    -v "$HERE/tlsgroup:/src:ro" -v "$WORK/agent/bundle.pem:/bundle.pem:ro" \
    -e GOFIPS140="$MODULE" -e GOTOOLCHAIN=local -e CGO_ENABLED=0 -e OFFERS="$OFFERS" -e SERVER_ID="$SERVER_ID" -e TARGETS="$TARGETS" \
    "$GO_IMAGE" sh -c '
        go build -trimpath -o /tmp/tlsgroup /src/main.go || exit 3
        go version -m /tmp/tlsgroup | grep -q "GOFIPS140=$GOFIPS140" || { echo "client lacks GOFIPS140"; exit 3; }
        for offer in $OFFERS; do
            GODEBUG=fips140=only /tmp/tlsgroup -bundle /bundle.pem -id "$SERVER_ID" -groups "$offer" \
                $TARGETS | sed "s/^/$offer /"
        done' 2>&1)" || true
group_of() { # <offer> <listener>
    printf '%s\n' "$GROUPS_OUT" | awk -v o="$1" -v l="$2" '$1 == o && $2 == l { $1 = ""; $2 = ""; sub(/^  /, ""); print; exit }'
}
for l in $LISTENERS; do
    got="$(group_of SecP384r1MLKEM1024,CurveP256 "$l")"
    [ "$got" = "SecP384r1MLKEM1024" ] \
        && pass "$l negotiates SecP384r1MLKEM1024 with a FIPS client offering it first" \
        || fail "$l with a FIPS client offering SecP384r1MLKEM1024 first ended on '${got}'"
    got="$(group_of X25519MLKEM768,SecP384r1MLKEM1024,CurveP256 "$l")"
    [ "$got" = "SecP384r1MLKEM1024" ] \
        && pass "$l picks SecP384r1MLKEM1024 when a FIPS client offers X25519MLKEM768 first" \
        || fail "$l with a FIPS client offering X25519MLKEM768 then SecP384r1MLKEM1024 ended on '${got}'"
    got="$(group_of X25519MLKEM768 "$l")"
    case "$got" in
        error*) pass "$l refuses a FIPS client offering X25519MLKEM768 alone" ;;
        *) fail "$l with a FIPS client offering X25519MLKEM768 alone ended on '${got}'" ;;
    esac
    got="$(group_of CurveP256 "$l")"
    [ "$got" = "CurveP256" ] \
        && pass "$l still accepts a FIPS client offering P-256 only" \
        || fail "$l with a FIPS client offering P-256 only ended on '${got}'"
    got="$(group_of CurveP384 "$l")"
    [ "$got" = "CurveP384" ] \
        && pass "$l accepts a FIPS client offering P-384 only" \
        || fail "$l with a FIPS client offering P-384 only ended on '${got}'"
    for g in CurveP521 SecP256r1MLKEM768; do
        got="$(group_of "$g" "$l")"
        case "$got" in
            error*) pass "$l refuses a FIPS client offering $g alone" ;;
            *) fail "$l with a FIPS client offering $g alone ended on '${got}'" ;;
        esac
    done
done
if [ "$FAILS" -ne 0 ]; then
    echo "--- FIPS client output"
    printf '%s\n' "$GROUPS_OUT" | tail -20
fi

if [ "$MODE" = target ]; then
    [ -z "$AGENT_CONTAINER" ] || module_check "$AGENT_CONTAINER" spire-agent only
else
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
    module_check "$TAG-agent" spire-agent only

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
    [ "$got" = "SecP384r1MLKEM1024" ] \
        && pass "agent from the agent image ends on SecP384r1MLKEM1024 on every connection" \
        || fail "agent from the agent image ended on '${got}'"

    # What the agent offers, from each of its ClientHellos: only the cipher
    # suites the module allows in approved mode, and exactly the group list
    # tls-groups.patch sets, in that order.
    APPROVED_SUITES=",TLS_AES_128_GCM_SHA256,TLS_AES_256_GCM_SHA384,TLS_ECDHE_ECDSA_WITH_AES_128_GCM_SHA256,TLS_ECDHE_ECDSA_WITH_AES_256_GCM_SHA384,TLS_ECDHE_RSA_WITH_AES_128_GCM_SHA256,TLS_ECDHE_RSA_WITH_AES_256_GCM_SHA384,"
    AGENT_GROUPS="SecP384r1MLKEM1024,CurveP384,CurveP256"
    hello_field() { # <name> <suites|groups>; every value that name's ClientHellos offered, one per line
        docker logs "$TAG-relay" 2>/dev/null | awk -v n="$1" -v f="$2=" '$1 == "hello" && $2 == n {
            for (i = 3; i <= NF; i++) if (index($i, f) == 1) print substr($i, length(f) + 1) }' \
            | tr ',' '\n' | sed '/^$/d' | sort -u
    }
    outside() { # <approved list>; reads values on stdin, prints those not in the list
        while read -r v; do case "$1" in *",$v,"*) ;; *) printf '%s ' "$v" ;; esac; done
    }
    offered="$(hello_field agent suites)"
    bad="$(printf '%s\n' "$offered" | outside "$APPROVED_SUITES")"
    if [ -z "$offered" ]; then
        fail "relay read no ClientHello from the agent ($(docker logs "$TAG-relay" 2>/dev/null | grep '^hello agent error' | head -1))"
    elif [ -z "$bad" ]; then
        pass "agent from the agent image offers only AES-GCM cipher suites ($(printf '%s\n' "$offered" | wc -l | tr -d ' ') offered)"
    else
        fail "agent from the agent image offers cipher suites outside approved mode: $bad"
    fi
    lists="$(docker logs "$TAG-relay" 2>/dev/null | awk '$1 == "hello" && $2 == "agent" {
        for (i = 3; i <= NF; i++) if (index($i, "groups=") == 1) print substr($i, 8) }' | sort -u)"
    if [ "$lists" = "$AGENT_GROUPS" ]; then
        pass "agent from the agent image offers $AGENT_GROUPS, in that order, in every ClientHello"
    else
        fail "agent from the agent image offers group lists other than $AGENT_GROUPS: $(printf '%s\n' "${lists:-none read}" | tr '\n' ' ')"
    fi

    if [ -n "$UPSTREAM_AGENT_IMAGE" ]; then
        TOKEN2="$(token "spiffe://$TD/node/probe-upstream")"
        agent_run upstream-agent "$UPSTREAM_AGENT_IMAGE" "$TOKEN2" 8083
        if wait_for 60 attested "$TOKEN2"; then
            pass "agent from the upstream image ($UPSTREAM_AGENT_IMAGE) attests to this server"
        else
            fail "agent from the upstream image ($UPSTREAM_AGENT_IMAGE) did not attest to this server"
        fi
        got="$(relay_groups upstream-agent)"
        [ "$got" = "CurveP384" ] \
            && pass "agent from the upstream image ends on CurveP384 (no hybrid group in common)" \
            || fail "agent from the upstream image ended on '${got}'"
    fi
fi

if [ "$FAILS" -ne 0 ]; then
    echo "spire-fips probe: $FAILS check(s) failed"
    exit 1
fi
echo "spire-fips probe: every check passed"
