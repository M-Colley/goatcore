#!/usr/bin/env bash
# Probe for admit-audit on the Go Cryptographic Module (row 8 of
# docs/design/validated-encryption-every-hop.md), in the shared probe format of
# that document's section 2: one line per check, parts in the order module,
# approved, refused, group.
#
# Usage: ops/admit-audit/tests/probe.sh <admit-audit binary>
#
# CI mode: the probe runs the binary itself on 127.0.0.1 against a throwaway
# Postgres container (role admit_audit, SCRAM-SHA-256, a one-row peers table)
# and a stand-in OTLP collector. admit-audit has three hops:
#   /metrics    served plain HTTP on 127.0.0.1 until row 10: N/A.
#   Postgres    client, the database hop: N/A here (hop-web-pg lane).
#   OTLP        client, the trace exporter (OTEL_EXPORTER_OTLP_ENDPOINT,
#               otel.go). An https:// endpoint dials TLS, verifying the
#               collector against the system roots, with no client
#               certificate; an http:// endpoint dials plain. The client-hop
#               PASS lines hold for https:// endpoints only. The probe points
#               SSL_CERT_FILE at its own CA and stands in for the collector:
#               ops/goat-pod-api/tests/tlsprobe for the approved handshake, the
#               unverifiable certificate and the groups, openssl s_server for
#               the cipher and group refusals.
#
# Parts:
#   module    the binary carries GOFIPS140=v1.0.0-c2097c7c and a default GODEBUG
#             of fips140=only; the running process logs FIPS mode, enforced, and
#             authenticates to Postgres (SCRAM-SHA-256) under it; it refuses to
#             start with GODEBUG=fips140=off.
#   approved  OTLP client hop: TLS 1.3 on P-256 to a collector it verifies.
#   refused   OTLP client hop: no export to a collector offering only TLS 1.3
#             ChaCha20, only TLS 1.2 ChaCha20 or only X25519, nor to one whose
#             certificate the trust store does not verify.
#   group     ADR 1305 decision 5. Step 1 (clients unchanged): admit-audit ends
#             on X25519MLKEM768 against a Go-default collector, and on
#             SecP256r1MLKEM768 with a collector accepting only that group.
#             Step 2: admit-audit offers SecP256r1MLKEM768 first; until it does,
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
    echo "usage: probe.sh <admit-audit binary>" >&2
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

# --- throwaway PKI: the CA in admit-audit's trust store, and one it lacks ------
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

# --- the database: role admit_audit with a SCRAM-SHA-256 password --------------
PGPASS="probe-$(openssl rand -hex 12)"
PG="admit-audit-probe-$$"
docker run -d --name "$PG" -p 127.0.0.1::5432 -e POSTGRES_PASSWORD="$PGPASS" -e POSTGRES_DB=netbird \
    -e POSTGRES_HOST_AUTH_METHOD=scram-sha-256 -e POSTGRES_INITDB_ARGS=--auth-host=scram-sha-256 \
    "$PG_IMAGE" > /dev/null || { echo "probe.sh: starting Postgres failed" >&2; PG=""; exit 2; }
i=0
until docker exec "$PG" pg_isready -q -h 127.0.0.1 -U postgres -d netbird 2>/dev/null; do
    i=$((i + 1))
    [ "$i" -lt 60 ] || { echo "probe.sh: Postgres did not become ready" >&2; exit 2; }
    sleep 1
done
docker exec -i -e PGPASSWORD="$PGPASS" "$PG" psql -q -v ON_ERROR_STOP=1 -h 127.0.0.1 -U postgres -d netbird > /dev/null <<SQL || { echo "probe.sh: seeding Postgres failed" >&2; exit 2; }
SET password_encryption = 'scram-sha-256';
CREATE ROLE admit_audit LOGIN PASSWORD '$PGPASS';
CREATE TABLE peers (id text PRIMARY KEY, account_id text, key text, ip inet, name text, user_id text, meta_hostname text);
INSERT INTO peers VALUES ('p1', 'a1', 'k1', '100.64.0.1', 'probe-peer', 'u1', 'probe-host');
GRANT SELECT ON peers TO admit_audit;
SQL
PGPORT="$(docker port "$PG" 5432/tcp | head -1 | sed 's/.*://')"
DSN="postgres://admit_audit:$PGPASS@127.0.0.1:$PGPORT/netbird?sslmode=disable"

# --- one admit-audit run: start it exporting to a collector stand-in, stop it -
# when the stand-in saw an export or admit-audit logged a TLS error. Leaves
# $W/c-<name>/{log,collector}. CLIENT_RESULT: "exported", "refused: <the
# exporter's TLS error>", or "none: <why>".
runaa() { # <dir> <endpoint> [env...]
    local d="$1" ep="$2" pid
    shift 2
    env SSL_CERT_FILE="$W/trust.crt" OTEL_EXPORTER_OTLP_ENDPOINT="$ep" OTEL_BSP_SCHEDULE_DELAY=200 "$@" \
        "$BIN" -dsn "$DSN" -site probe -poll 1s -listen "127.0.0.1:$("$W/tlsprobe" freeport)" > "$d/log" 2>&1 &
    pid=$!
    PIDS="$PIDS $pid"
    local i=0
    while [ "$i" -lt 200 ]; do
        grep -q '^request POST ' "$d/collector" 2>/dev/null && break
        grep -Eq 'tls: |x509: |refusing to start|db unreachable' "$d/log" 2>/dev/null && break
        kill -0 "$pid" 2>/dev/null || break
        sleep 0.1
        i=$((i + 1))
    done
    # admit-audit flushes its spans when it stops.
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
    runaa "$d" "https://$addr"
    line="$(grep -m1 -E 'tls: |x509: ' "$d/log")"
    if grep -q '^request POST /v1/traces' "$d/collector"; then
        CLIENT_RESULT="exported"
    elif [ -n "$line" ]; then
        CLIENT_RESULT="refused: $line"
    else
        CLIENT_RESULT="none: $(grep -m1 -vE 'FIPS 140-3|listening on|"event"' "$d/log" | cut -c1-120)"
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
LINE="$(grep -m1 'FIPS 140-3:' "$W/c-approved/log" | sed 's/.*FIPS 140-3:/FIPS 140-3:/')"
if printf '%s\n' "$LINE" | grep -q "GOFIPS140=$MODULE), fips140 enabled=true enforced=true"; then
    pass "module: the running process runs the module in FIPS mode, enforced ($LINE)"
else
    fail "module: the running process runs the module in FIPS mode, enforced (log: ${LINE:-no FIPS line})"
fi
if grep -q '"count":1,"event":"seed"' "$W/c-approved/log"; then
    pass "module: the running process authenticates to Postgres with SCRAM-SHA-256 and reads peers (seed event, 1 peer)"
else
    fail "module: the running process authenticates to Postgres with SCRAM-SHA-256 and reads peers ($(grep -m1 -E 'db unreachable|seed query failed' "$W/c-approved/log" | cut -c1-120))"
fi
mkdir -p "$W/off"
env GODEBUG=fips140=off "$BIN" -dsn "postgres://admit_audit@127.0.0.1:9/netbird?sslmode=disable&connect_timeout=1" -site probe \
    -listen "127.0.0.1:$("$W/tlsprobe" freeport)" > "$W/off/log" 2>&1 &
OFFPID=$!
PIDS="$PIDS $OFFPID"
waitfor "$W/off/log" 'refusing to start|db unreachable|listening on' 5 || true
stop "$OFFPID"
if grep -q 'not in FIPS mode' "$W/off/log"; then
    pass "module: admit-audit refuses to start with GODEBUG=fips140=off ($(grep -m1 -o 'the Go Cryptographic Module is not in FIPS mode' "$W/off/log"))"
else
    fail "module: admit-audit refuses to start with GODEBUG=fips140=off (it started)"
fi

# --- approved -------------------------------------------------------------------
na "approved: served hop, /metrics (served hop is plain HTTP until row 10)"
na "approved: Postgres client hop (database hop: hop-web-pg lane)"
HS="$(grep -m1 '^handshake ' "$W/c-approved/collector")"
if [ "$CLIENT_RESULT" = exported ] && printf '%s\n' "$HS" | grep -qE '^handshake TLS 1\.3 TLS_AES_(128_GCM_SHA256|256_GCM_SHA384) P-256$'; then
    pass "approved: OTLP client hop: admit-audit exports to a collector it verifies against its trust store (${HS#handshake }; POST /v1/traces)"
else
    fail "approved: OTLP client hop: admit-audit exports to a collector it verifies against its trust store (${HS:-no handshake}; $CLIENT_RESULT)"
fi
na "approved: client certificate (the OTLP exporter presents none; the collector hop is row 10)"
na "approved: OTLP client hop with an http:// endpoint (it dials plain HTTP; the client-hop PASS lines hold for https:// endpoints only)"

# --- refused --------------------------------------------------------------------
na "refused: served hop, /metrics (served hop is plain HTTP until row 10)"
clientrefused() { # <name> <what> <s_server args...>
    local name="$1" what="$2" ev
    shift 2
    clientrun "$name" openssl -cert "$W/collector.crt" -key "$W/collector.key" "$@"
    case "$CLIENT_RESULT" in
        refused:*)
            ev="$(alertof "$(cat "$W/c-$name/collector")")"
            pass "refused: OTLP client hop: admit-audit does not export to a collector offering $what (collector: ${ev:-no detail}; admit-audit: $(printf '%s' "${CLIENT_RESULT#refused: }" | sed 's/.*: //'))"
            ;;
        exported) fail "refused: OTLP client hop: admit-audit does not export to a collector offering $what (it exported)" ;;
        *)
            # s_server -www answers no POST: an export that completed the
            # handshake times out, and s_server records no alert.
            if grep -q 'traces export:.*timeout' "$W/c-$name/log" && ! grep -q 'alert' "$W/c-$name/collector"; then
                fail "refused: OTLP client hop: admit-audit does not export to a collector offering $what (the handshake completed; the export then timed out)"
            else
                fail "refused: OTLP client hop: admit-audit does not export to a collector offering $what ($CLIENT_RESULT)"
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
        pass "refused: OTLP client hop: admit-audit does not export to a collector whose certificate its trust store does not verify (admit-audit sent: ${ALERT#remote error: tls: }; $(printf '%s' "$CLIENT_RESULT" | sed 's/.*: //'))" ;;
    *) fail "refused: OTLP client hop: admit-audit does not export to a collector whose certificate its trust store does not verify ($CLIENT_RESULT)" ;;
esac

# --- group (ADR 1305 decision 5) ------------------------------------------------
na "group: served hop, /metrics (served hop is plain HTTP until row 10)"
clientrun default go -cert "$W/collector.crt" -key "$W/collector.key"
HS="$(grep -m1 '^handshake ' "$W/c-default/collector")"
if [ "$CLIENT_RESULT" = exported ] && printf '%s\n' "$HS" | grep -q '^handshake TLS 1\.3 [A-Z0-9_]* X25519MLKEM768$'; then
    pass "group: admit-audit ends on X25519MLKEM768 against a Go-default collector (step 1: clients unchanged) (${HS#handshake })"
else
    fail "group: admit-audit ends on X25519MLKEM768 against a Go-default collector (step 1: clients unchanged) (${HS:-no handshake}; $CLIENT_RESULT)"
fi
OFFERED="$(grep -m1 '^offered ' "$W/c-default/collector")"
FIRST="${OFFERED#offered }"
FIRST="${FIRST%%,*}"
if [ -z "$FIRST" ]; then
    fail "group: client hop: admit-audit offers SecP256r1MLKEM768 first (the collector stand-in recorded no offered groups)"
elif [ "$FIRST" = SecP256r1MLKEM768 ]; then
    pass "group: client hop: admit-audit offers SecP256r1MLKEM768 first (${OFFERED})"
else
    na "group: client hop: admit-audit offers SecP256r1MLKEM768 first (designed: ADR 1305 step 2)"
fi
clientrun pq go -cert "$W/collector.crt" -key "$W/collector.key" -groups SecP256r1MLKEM768
HS="$(grep -m1 '^handshake ' "$W/c-pq/collector")"
if [ "$CLIENT_RESULT" = exported ] && printf '%s\n' "$HS" | grep -q ' SecP256r1MLKEM768$'; then
    pass "group: client hop: admit-audit ends on SecP256r1MLKEM768 with a collector accepting only that group (${HS#handshake })"
else
    fail "group: client hop: admit-audit ends on SecP256r1MLKEM768 with a collector accepting only that group (${HS:-no handshake}; $CLIENT_RESULT)"
fi

if [ "$FAILS" -eq 0 ]; then
    echo "admit-audit probe: every part passed"
    exit 0
fi
echo "admit-audit probe: $FAILS part(s) failed"
exit 1
