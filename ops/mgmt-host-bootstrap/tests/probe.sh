#!/usr/bin/env bash
# Probe for mgmt-host-bootstrap on the Go Cryptographic Module (row 8 of
# docs/design/validated-encryption-every-hop.md), in the shared probe format of
# that document's section 2: one line per check, parts in the order module,
# approved, refused, group.
#
# Usage: ops/mgmt-host-bootstrap/tests/probe.sh <mgmt-host-bootstrap binary>
#
# CI mode: the probe runs the CLI itself against a throwaway Postgres container
# (SCRAM-SHA-256, NetBird's setup_keys table) and a stand-in OTLP collector, one
# `create-setup-key` per check. mgmt-host-bootstrap is a one-shot CLI with two
# hops and no listener:
#   Postgres    client, the database hop: N/A here (hop-web-pg lane).
#   OTLP        client, the trace exporter (OTEL_EXPORTER_OTLP_ENDPOINT,
#               otel.go), flushed when the command exits. An https:// endpoint
#               dials TLS, verifying the collector against the system roots,
#               with no client certificate; an http:// endpoint dials plain.
#               The client-hop PASS lines hold for https:// endpoints only. The
#               probe points SSL_CERT_FILE at its own CA and stands in for the
#               collector: ops/goat-pod-api/tests/tlsprobe for the approved
#               handshake, the unverifiable certificate and the groups,
#               openssl s_server for the cipher and group refusals.
#
# Parts:
#   module    the binary carries GOFIPS140=v1.0.0-c2097c7c and a default GODEBUG
#             of fips140=only; the running process reports FIPS mode, enforced,
#             authenticates to Postgres (SCRAM-SHA-256) under it and stores the
#             setup key's SHA-256 hash, which the probe recomputes; it refuses
#             to start with GODEBUG=fips140=off.
#   approved  OTLP client hop: TLS 1.3 on P-256 to a collector it verifies.
#   refused   OTLP client hop: no export to a collector offering only TLS 1.3
#             ChaCha20, only TLS 1.2 ChaCha20 or only X25519, nor to one whose
#             certificate the trust store does not verify.
#   group     ADR 1305 decision 5. Step 1 (clients unchanged): the CLI ends on
#             X25519MLKEM768 against a Go-default collector, and on
#             SecP256r1MLKEM768 with a collector accepting only that group.
#             Step 2: the CLI offers SecP256r1MLKEM768 first; until it does,
#             that line is N/A (designed: ADR 1305 step 2).
#
# PROBE_KEEP=1 keeps the work directory (logs, openssl output) for a reader.
#
# Needs: go (to read build settings and build the stand-in), openssl 3, docker,
# bash 3.2. Exit 0 when every check passed, 1 when one failed, 2 on bad arguments.
set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
MODULE="v1.0.0-c2097c7c"
# The image ops/postgres/docker-compose.yml pins.
PG_IMAGE="postgres:16.4@sha256:e62fbf9d3e2b49816a32c400ed2dba83e3b361e6833e624024309c35d334b412"

BIN="${1:-}"
if [ -z "$BIN" ] || [ "$#" -ne 1 ]; then
    echo "usage: probe.sh <mgmt-host-bootstrap binary>" >&2
    exit 2
fi
[ -x "$BIN" ] || { echo "probe.sh: $BIN is not an executable file" >&2; exit 2; }
case "$BIN" in /*) ;; *) BIN="$(pwd)/$BIN" ;; esac

W="$(mktemp -d)"
FAILS=0
PIDS=""
PG=""

pass() { printf 'PASS  %s\n' "$*"; }
fail() { printf 'FAIL  %s\n' "$*"; FAILS=$((FAILS + 1)); }
na() { printf 'N/A   %s\n' "$*"; }

cleanup() {
    for p in $PIDS; do kill "$p" 2>/dev/null; done
    wait 2>/dev/null
    [ -n "$PG" ] && docker rm -f "$PG" > /dev/null 2>&1
    true
    if [ -n "${PROBE_KEEP:-}" ]; then
        echo "probe.sh: work directory kept: $W" >&2
    else
        rm -rf "$W"
    fi
}
trap cleanup EXIT

# --- the collector stand-in (goat-pod-api's FIPS client and stand-in portal) --
( cd "$HERE/../../goat-pod-api" && GOFIPS140="$MODULE" CGO_ENABLED=0 go build -o "$W/tlsprobe" ./tests/tlsprobe ) \
    || { echo "probe.sh: building the stand-in failed" >&2; exit 2; }

# --- throwaway PKI: the CA in the CLI's trust store, and one it lacks ------
mkca() { # <name> <cn>
    openssl genpkey -algorithm EC -pkeyopt ec_paramgen_curve:P-256 -out "$W/$1.key" 2>/dev/null
    openssl req -x509 -new -key "$W/$1.key" -subj "/CN=$2" -days 2 -out "$W/$1.crt" \
        -addext basicConstraints=critical,CA:TRUE -addext keyUsage=critical,keyCertSign,cRLSign 2>/dev/null
    [ -s "$W/$1.crt" ] || { echo "probe.sh: minting $1 failed" >&2; exit 2; }
}
mkcert() { # <name> <signing CA>
    openssl genpkey -algorithm EC -pkeyopt ec_paramgen_curve:P-256 -out "$W/$1.key" 2>/dev/null
    openssl req -new -key "$W/$1.key" -subj "/CN=$1" -out "$W/$1.csr" 2>/dev/null
    printf 'subjectAltName=IP:127.0.0.1\nextendedKeyUsage=serverAuth\nkeyUsage=critical,digitalSignature\n' > "$W/$1.ext"
    openssl x509 -req -in "$W/$1.csr" -CA "$W/$2.crt" -CAkey "$W/$2.key" -CAcreateserial \
        -days 2 -extfile "$W/$1.ext" -out "$W/$1.crt" 2>/dev/null
    [ -s "$W/$1.crt" ] || { echo "probe.sh: minting $1 failed" >&2; exit 2; }
}
mkca trust collector-ca
mkca otherca other-ca
mkcert collector trust
mkcert stranger otherca
chmod 600 "$W"/*.key

waitfor() { # <file> <extended regex> <seconds>
    local i=0
    while [ "$i" -lt $(($3 * 10)) ]; do
        grep -Eq "$2" "$1" 2>/dev/null && return 0
        sleep 0.1
        i=$((i + 1))
    done
    return 1
}
stop() { kill "$1" 2>/dev/null; wait "$1" 2>/dev/null; }

# --- the database: NetBird's setup_keys table, SCRAM-SHA-256 ---------------------
PGPASS="probe-$(openssl rand -hex 12)"
PG="mgmt-host-bootstrap-probe-$$"
docker run -d --name "$PG" -p 127.0.0.1::5432 -e POSTGRES_PASSWORD="$PGPASS" -e POSTGRES_DB=netbird \
    -e POSTGRES_HOST_AUTH_METHOD=scram-sha-256 -e POSTGRES_INITDB_ARGS=--auth-host=scram-sha-256 \
    "$PG_IMAGE" > /dev/null || { echo "probe.sh: starting Postgres failed" >&2; PG=""; exit 2; }
i=0
until docker exec "$PG" pg_isready -q -h 127.0.0.1 -U postgres -d netbird 2>/dev/null; do
    i=$((i + 1))
    [ "$i" -lt 60 ] || { echo "probe.sh: Postgres did not become ready" >&2; exit 2; }
    sleep 1
done
psqlq() { docker exec -i -e PGPASSWORD="$PGPASS" "$PG" psql -qtA -v ON_ERROR_STOP=1 -h 127.0.0.1 -U postgres -d netbird "$@"; }
# The columns create-setup-key writes (main.go), as NetBird's management creates them.
psqlq > /dev/null <<SQL || { echo "probe.sh: seeding Postgres failed" >&2; exit 2; }
CREATE TABLE setup_keys (id text PRIMARY KEY, account_id text, key text, key_secret text, name text, type text,
  created_at timestamptz, expires_at timestamptz, updated_at timestamptz, revoked boolean, used_times bigint,
  usage_limit bigint, ephemeral boolean, auto_groups text);
SQL
PGPORT="$(docker port "$PG" 5432/tcp | head -1 | sed 's/.*://')"
DSN="postgres://postgres:$PGPASS@127.0.0.1:$PGPORT/netbird?sslmode=disable"

# --- one CLI run: create-setup-key exporting to a collector stand-in ------------
# Leaves $W/c-<name>/{log,collector}. CLIENT_RESULT: "exported", "refused: <the
# exporter's TLS error>", or "none: <why>". The CLI bounds its flush to 5 s.
runmhb() { # <dir> <endpoint> [env...]
    local d="$1" ep="$2" pid
    shift 2
    env SSL_CERT_FILE="$W/trust.crt" OTEL_EXPORTER_OTLP_ENDPOINT="$ep" "$@" \
        "$BIN" create-setup-key --dsn "$DSN" --account acc_probe --role peer --ttl 1h \
        --name "probe-$(basename "$d")" > "$d/log" 2>&1 &
    pid=$!
    PIDS="$PIDS $pid"
    local i=0
    while [ "$i" -lt 150 ] && kill -0 "$pid" 2>/dev/null; do
        sleep 0.1
        i=$((i + 1))
    done
    stop "$pid"
}
clientrun() { # <name> <collector kind: go|openssl> <collector args...>
    local name="$1" kind="$2" d="$W/c-$1" addr ppid line
    shift 2
    mkdir -p "$d"
    case "$kind" in
        go)
            "$W/tlsprobe" portal -addr-file "$d/addr" "$@" > "$d/collector" 2>&1 &
            ppid=$!
            waitfor "$d/addr" . 10 || { CLIENT_RESULT="none: collector stand-in did not start"; stop "$ppid"; return; }
            addr="$(cat "$d/addr")"
            ;;
        openssl)
            addr="127.0.0.1:$("$W/tlsprobe" freeport)"
            openssl s_server -accept "$addr" -www "$@" > "$d/collector" 2>&1 < /dev/null &
            ppid=$!
            waitfor "$d/collector" ACCEPT 10 || { CLIENT_RESULT="none: openssl s_server did not start"; stop "$ppid"; return; }
            ;;
    esac
    PIDS="$PIDS $ppid"
    runmhb "$d" "https://$addr"
    line="$(grep -m1 -E 'tls: |x509: ' "$d/log")"
    if grep -q '^request POST /v1/traces' "$d/collector"; then
        CLIENT_RESULT="exported"
    elif [ -n "$line" ]; then
        CLIENT_RESULT="refused: $line"
    else
        CLIENT_RESULT="none: $(grep -m1 -vE 'FIPS 140-3|setup_key_id|plaintext|expires_in|^$' "$d/log" | cut -c1-120)"
    fi
    stop "$ppid"
}
alertof() { # <openssl output>: "alert <text>, <number>", else the openssl reason
    local text num
    num="$(printf '%s\n' "$1" | sed -n 's/.*alert number \([0-9][0-9]*\).*/\1/p' | head -1)"
    text="$(printf '%s\n' "$1" | grep -m1 -oE 'alert [a-z][a-z ]*[a-z]' | grep -v '^alert number')"
    if [ -n "$num" ]; then
        printf '%s, %s' "${text:-alert}" "$num"
    else
        printf '%s\n' "$1" | sed -n 's/.*SSL routines:[^:]*:\([^:]*\):.*/\1/p' | head -1
    fi
}

# --- module ---------------------------------------------------------------------
BI="$(go version -m "$BIN" 2>/dev/null)"
if printf '%s\n' "$BI" | grep -qx "	build	GOFIPS140=$MODULE"; then
    pass "module: build setting GOFIPS140=$MODULE (go version -m)"
else
    fail "module: build setting GOFIPS140=$MODULE (go version -m: $(printf '%s\n' "$BI" | grep -m1 GOFIPS140 || echo none))"
fi
if printf '%s\n' "$BI" | grep -E '^	build	DefaultGODEBUG=' | grep -qE '(=|,)fips140=only(,|$)'; then
    pass "module: the binary's default GODEBUG carries fips140=only (go version -m)"
else
    fail "module: the binary's default GODEBUG carries fips140=only"
fi
clientrun approved go -cert "$W/collector.crt" -key "$W/collector.key" -groups P-256
LINE="$(grep -m1 'FIPS 140-3:' "$W/c-approved/log")"
if printf '%s\n' "$LINE" | grep -q "GOFIPS140=$MODULE), fips140 enabled=true enforced=true"; then
    pass "module: the running process runs the module in FIPS mode, enforced ($LINE)"
else
    fail "module: the running process runs the module in FIPS mode, enforced (output: ${LINE:-no FIPS line})"
fi
SKID="$(sed -n 's/^setup_key_id: *//p' "$W/c-approved/log" | head -1)"
PLAIN="$(sed -n 's/^plaintext: *//p' "$W/c-approved/log" | head -1)"
STORED=""
[ -n "$SKID" ] && STORED="$(psqlq -c "SELECT key FROM setup_keys WHERE id = '$SKID'" 2>/dev/null)"
WANT=""
[ -n "$PLAIN" ] && WANT="$(printf '%s' "$PLAIN" | openssl dgst -sha256 -binary | openssl base64 -A)"
if [ -n "$STORED" ] && [ "$STORED" = "$WANT" ]; then
    pass "module: the running process authenticates to Postgres with SCRAM-SHA-256 and stores the setup key's SHA-256 hash ($SKID; hash recomputed with openssl)"
else
    fail "module: the running process authenticates to Postgres with SCRAM-SHA-256 and stores the setup key's SHA-256 hash (id ${SKID:-none}; stored ${STORED:-none}; want ${WANT:-none}; $(grep -m1 -iE 'error|failed|refused' "$W/c-approved/log" | cut -c1-120))"
fi
mkdir -p "$W/off"
env GODEBUG=fips140=off "$BIN" --version > "$W/off/log" 2>&1
if grep -q 'not in FIPS mode' "$W/off/log"; then
    pass "module: mgmt-host-bootstrap refuses to start with GODEBUG=fips140=off ($(grep -m1 -o 'the Go Cryptographic Module is not in FIPS mode' "$W/off/log"))"
else
    fail "module: mgmt-host-bootstrap refuses to start with GODEBUG=fips140=off (it started)"
fi

# --- approved -------------------------------------------------------------------
na "approved: served hop (mgmt-host-bootstrap is a one-shot CLI and serves nothing)"
na "approved: Postgres client hop (database hop: hop-web-pg lane)"
HS="$(grep -m1 '^handshake ' "$W/c-approved/collector")"
if [ "$CLIENT_RESULT" = exported ] && printf '%s\n' "$HS" | grep -qE '^handshake TLS 1\.3 TLS_AES_(128_GCM_SHA256|256_GCM_SHA384) P-256$'; then
    pass "approved: OTLP client hop: mgmt-host-bootstrap exports to a collector it verifies against its trust store (${HS#handshake }; POST /v1/traces)"
else
    fail "approved: OTLP client hop: mgmt-host-bootstrap exports to a collector it verifies against its trust store (${HS:-no handshake}; $CLIENT_RESULT)"
fi
na "approved: client certificate (the OTLP exporter presents none; the collector hop is row 10)"
na "approved: OTLP client hop with an http:// endpoint (it dials plain HTTP; the client-hop PASS lines hold for https:// endpoints only)"

# --- refused --------------------------------------------------------------------
na "refused: served hop (mgmt-host-bootstrap is a one-shot CLI and serves nothing)"
clientrefused() { # <name> <what> <s_server args...>
    local name="$1" what="$2" ev
    shift 2
    clientrun "$name" openssl -cert "$W/collector.crt" -key "$W/collector.key" "$@"
    case "$CLIENT_RESULT" in
        refused:*)
            ev="$(alertof "$(cat "$W/c-$name/collector")")"
            pass "refused: OTLP client hop: mgmt-host-bootstrap does not export to a collector offering $what (collector: ${ev:-no detail}; mgmt-host-bootstrap: $(printf '%s' "${CLIENT_RESULT#refused: }" | sed 's/.*: //'))"
            ;;
        exported) fail "refused: OTLP client hop: mgmt-host-bootstrap does not export to a collector offering $what (it exported)" ;;
        *)
            # s_server -www answers no POST: an export that completed the
            # handshake runs into the CLI's 5 s flush bound, and s_server
            # records no alert.
            if grep -q 'otel shutdown: context deadline exceeded' "$W/c-$name/log" && ! grep -q 'alert' "$W/c-$name/collector"; then
                fail "refused: OTLP client hop: mgmt-host-bootstrap does not export to a collector offering $what (the handshake completed; the export then timed out)"
            else
                fail "refused: OTLP client hop: mgmt-host-bootstrap does not export to a collector offering $what ($CLIENT_RESULT)"
            fi
            ;;
    esac
}
clientrefused c13 "only TLS 1.3 TLS_CHACHA20_POLY1305_SHA256" -tls1_3 -ciphersuites TLS_CHACHA20_POLY1305_SHA256
clientrefused c12 "only TLS 1.2 ECDHE-ECDSA-CHACHA20-POLY1305" -tls1_2 -cipher ECDHE-ECDSA-CHACHA20-POLY1305
clientrefused x25519 "only X25519 key exchange" -tls1_3 -groups X25519
clientrun stranger go -cert "$W/stranger.crt" -key "$W/stranger.key"
ALERT="$(grep -m1 -o 'remote error: tls: [a-z ]*' "$W/c-stranger/collector")"
case "$CLIENT_RESULT" in
    refused:*x509*|refused:*certificate*)
        pass "refused: OTLP client hop: mgmt-host-bootstrap does not export to a collector whose certificate its trust store does not verify (mgmt-host-bootstrap sent: ${ALERT#remote error: tls: }; $(printf '%s' "$CLIENT_RESULT" | sed 's/.*: //'))" ;;
    *) fail "refused: OTLP client hop: mgmt-host-bootstrap does not export to a collector whose certificate its trust store does not verify ($CLIENT_RESULT)" ;;
esac

# --- group (ADR 1305 decision 5) ------------------------------------------------
na "group: served hop (mgmt-host-bootstrap is a one-shot CLI and serves nothing)"
clientrun default go -cert "$W/collector.crt" -key "$W/collector.key"
HS="$(grep -m1 '^handshake ' "$W/c-default/collector")"
if [ "$CLIENT_RESULT" = exported ] && printf '%s\n' "$HS" | grep -q '^handshake TLS 1\.3 [A-Z0-9_]* X25519MLKEM768$'; then
    pass "group: mgmt-host-bootstrap ends on X25519MLKEM768 against a Go-default collector (step 1: clients unchanged) (${HS#handshake })"
else
    fail "group: mgmt-host-bootstrap ends on X25519MLKEM768 against a Go-default collector (step 1: clients unchanged) (${HS:-no handshake}; $CLIENT_RESULT)"
fi
OFFERED="$(grep -m1 '^offered ' "$W/c-default/collector")"
FIRST="${OFFERED#offered }"
FIRST="${FIRST%%,*}"
if [ -z "$FIRST" ]; then
    fail "group: client hop: mgmt-host-bootstrap offers SecP256r1MLKEM768 first (the collector stand-in recorded no offered groups)"
elif [ "$FIRST" = SecP256r1MLKEM768 ]; then
    pass "group: client hop: mgmt-host-bootstrap offers SecP256r1MLKEM768 first (${OFFERED})"
else
    na "group: client hop: mgmt-host-bootstrap offers SecP256r1MLKEM768 first (designed: ADR 1305 step 2)"
fi
clientrun pq go -cert "$W/collector.crt" -key "$W/collector.key" -groups SecP256r1MLKEM768
HS="$(grep -m1 '^handshake ' "$W/c-pq/collector")"
if [ "$CLIENT_RESULT" = exported ] && printf '%s\n' "$HS" | grep -q ' SecP256r1MLKEM768$'; then
    pass "group: client hop: mgmt-host-bootstrap ends on SecP256r1MLKEM768 with a collector accepting only that group (${HS#handshake })"
else
    fail "group: client hop: mgmt-host-bootstrap ends on SecP256r1MLKEM768 with a collector accepting only that group (${HS:-no handshake}; $CLIENT_RESULT)"
fi

if [ "$FAILS" -eq 0 ]; then
    echo "mgmt-host-bootstrap probe: every part passed"
    exit 0
fi
echo "mgmt-host-bootstrap probe: $FAILS part(s) failed"
exit 1
