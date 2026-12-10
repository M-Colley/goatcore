#!/usr/bin/env bash
# Probe for goat-zenoh-portal on the Go Cryptographic Module (row 8 of
# docs/design/validated-encryption-every-hop.md), in the shared probe format of
# that document's section 2: one line per check, parts in the order module,
# approved, refused, group.
#
# Usage: ops/goat-zenoh-portal/tests/fips-probe.sh <portal binary> <store-migrate binary>
#
# CI mode: the probe runs `portal serve` itself on 127.0.0.1 against a throwaway
# Postgres container (the registry schema from `portal install-sql`, a login
# role with a SCRAM-SHA-256 password) and two stand-in servers, one for each
# hop the portal dials over TLS:
#   NetBird management API  netbirdpoll (PORTAL_NETBIRD_MGMT_URL): TLS verified
#                           against the system trust store, a bearer token, no
#                           client certificate.
#   audit storage (S3)      audittail (PORTAL_AUDIT_S3_ENDPOINT): https only,
#                           verified against PORTAL_AUDIT_S3_CA_BUNDLE alone, no
#                           client certificate; requests signed with the access
#                           key. serve refuses to start on any other scheme.
# The probe points SSL_CERT_FILE and the CA bundle at its own CA. Stand-ins:
# ops/goat-pod-api/tests/tlsprobe for the approved handshake, the unverifiable
# certificate and the groups; openssl s_server for the cipher and group
# refusals. The portal's other hops are plain until another row (N/A): its
# listener and problem pages (row 7), the Kratos admin API (row 7), the Zenoh
# REST API, Prometheus and the notify console (row 10), and Postgres (the
# database hop).
#
# Parts:
#   module    both binaries carry GOFIPS140=v1.0.0-c2097c7c and a default
#             GODEBUG of fips140=only; the running portal logs FIPS mode,
#             enforced, and opens its registry with SCRAM-SHA-256 under it; both
#             refuse to start with GODEBUG=fips140=off.
#   approved  each TLS client hop: TLS 1.3 on P-256 to a server it verifies.
#   refused   each TLS client hop: no connection to a server offering only TLS
#             1.3 ChaCha20, only TLS 1.2 ChaCha20 or only X25519, nor to one
#             whose certificate it does not verify; serve refuses an http://
#             audit storage endpoint.
#   group     ADR 1305 decision 5. Step 1 (clients unchanged): each hop ends on
#             X25519MLKEM768 against a Go-default server, and on
#             SecP256r1MLKEM768 with a server accepting only that group. Step 2:
#             the portal offers SecP256r1MLKEM768 first; until it does, that
#             line is N/A (designed: ADR 1305 step 2).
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
NB="NetBird management API client hop"
S3="audit storage client hop"

if [ "$#" -ne 2 ]; then
    echo "usage: fips-probe.sh <portal binary> <store-migrate binary>" >&2
    exit 2
fi
BIN="$1"
MIG="$2"
for b in "$BIN" "$MIG"; do
    [ -x "$b" ] || { echo "fips-probe.sh: $b is not an executable file" >&2; exit 2; }
done
case "$BIN" in /*) ;; *) BIN="$(pwd)/$BIN" ;; esac
case "$MIG" in /*) ;; *) MIG="$(pwd)/$MIG" ;; esac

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
        echo "fips-probe.sh: work directory kept: $W" >&2
    else
        rm -rf "$W"
    fi
}
trap cleanup EXIT

# --- the stand-in servers (goat-pod-api's FIPS client and stand-in portal) ----
( cd "$HERE/../../goat-pod-api" && GOFIPS140="$MODULE" CGO_ENABLED=0 go build -o "$W/tlsprobe" ./tests/tlsprobe ) \
    || { echo "fips-probe.sh: building the stand-in failed" >&2; exit 2; }

# --- throwaway PKI: the CA the portal trusts, and one it does not -------------
mkca() { # <name> <cn>
    openssl genpkey -algorithm EC -pkeyopt ec_paramgen_curve:P-256 -out "$W/$1.key" 2>/dev/null
    openssl req -x509 -new -key "$W/$1.key" -subj "/CN=$2" -days 2 -out "$W/$1.crt" \
        -addext basicConstraints=critical,CA:TRUE -addext keyUsage=critical,keyCertSign,cRLSign 2>/dev/null
    [ -s "$W/$1.crt" ] || { echo "fips-probe.sh: minting $1 failed" >&2; exit 2; }
}
mkcert() { # <name> <signing CA>
    openssl genpkey -algorithm EC -pkeyopt ec_paramgen_curve:P-256 -out "$W/$1.key" 2>/dev/null
    openssl req -new -key "$W/$1.key" -subj "/CN=$1" -out "$W/$1.csr" 2>/dev/null
    printf 'subjectAltName=IP:127.0.0.1\nextendedKeyUsage=serverAuth\nkeyUsage=critical,digitalSignature\n' > "$W/$1.ext"
    openssl x509 -req -in "$W/$1.csr" -CA "$W/$2.crt" -CAkey "$W/$2.key" -CAcreateserial \
        -days 2 -extfile "$W/$1.ext" -out "$W/$1.crt" 2>/dev/null
    [ -s "$W/$1.crt" ] || { echo "fips-probe.sh: minting $1 failed" >&2; exit 2; }
}
mkca trust probe-ca
mkca otherca other-ca
mkcert server trust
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

# --- the registry: the schema from install-sql, a SCRAM-SHA-256 login ---------
DBPASS="probe-$(openssl rand -hex 12)"
PG="portal-fips-probe-$$"
docker run -d --name "$PG" -p 127.0.0.1::5432 -e POSTGRES_HOST_AUTH_METHOD=trust "$PG_IMAGE" > /dev/null \
    || { echo "fips-probe.sh: starting Postgres failed" >&2; PG=""; exit 2; }
i=0
until docker exec "$PG" pg_isready -q -h 127.0.0.1 -U postgres 2>/dev/null; do
    i=$((i + 1))
    [ "$i" -lt 60 ] || { echo "fips-probe.sh: Postgres did not become ready" >&2; exit 2; }
    sleep 1
done
{
    echo "SET password_encryption = 'scram-sha-256';"
    echo "CREATE ROLE portal_owner NOLOGIN;"
    echo "CREATE ROLE portal LOGIN PASSWORD '$DBPASS';"
} | docker exec -i "$PG" psql -q -v ON_ERROR_STOP=1 -U postgres > /dev/null \
    || { echo "fips-probe.sh: creating the roles failed" >&2; exit 2; }
"$BIN" install-sql --owner portal_owner --login portal | docker exec -i "$PG" psql -q -v ON_ERROR_STOP=1 -U postgres > "$W/install-sql.log" 2>&1 \
    || { echo "fips-probe.sh: installing the registry schema failed (see install-sql.log)" >&2; exit 2; }
# The login role authenticates with SCRAM-SHA-256 over TCP; everything else trusts.
docker exec "$PG" sh -c 'sed -i "s/^host all all all trust$/host all all all scram-sha-256/" "$PGDATA/pg_hba.conf"' \
    && docker exec "$PG" psql -q -U postgres -c 'SELECT pg_reload_conf()' > /dev/null \
    || { echo "fips-probe.sh: requiring SCRAM-SHA-256 failed" >&2; exit 2; }
PGPORT="$(docker port "$PG" 5432/tcp | head -1 | sed 's/.*://')"
DSN="postgres://portal:$DBPASS@127.0.0.1:$PGPORT/postgres?sslmode=disable"
mkdir -p "$W/state/bundles" "$W/state/recipient-keys" "$W/state/schemas" "$W/state/acl"
echo '{}' > "$W/state/acl.json5"

# --- one portal run: serve against two stand-ins, stop once both hops answered --
# Leaves $W/c-<name>/{log,nb,s3}.
runp() { # <dir> <NetBird URL> <audit storage URL> [env...]
    local d="$1" nb="$2" s3="$3" pid i=0
    shift 3
    env SSL_CERT_FILE="$W/trust.crt" PORTAL_DB_DSN="$DSN" \
        PORTAL_VENDOR_BUNDLE_DIR="$W/state/bundles" PORTAL_RECIPIENT_KEYS_DIR="$W/state/recipient-keys" \
        PORTAL_SCHEMA_DIR="$W/state/schemas" \
        PORTAL_NETBIRD_MGMT_URL="$nb" PORTAL_NETBIRD_API_TOKEN=probe-pat PORTAL_NETBIRD_POLL_INTERVAL=1s \
        PORTAL_AUDIT_S3_ENDPOINT="$s3" PORTAL_AUDIT_S3_CA_BUNDLE="$W/trust.crt" PORTAL_AUDIT_S3_BUCKET=audit-integrity \
        PORTAL_AUDIT_S3_ACCESS_KEY=probe-reader PORTAL_AUDIT_S3_SECRET_KEY="probe-$(openssl rand -hex 16)" \
        PORTAL_AUDIT_TAIL_INTERVAL=1s "$@" \
        "$BIN" serve --listen "127.0.0.1:$("$W/tlsprobe" freeport)" --operator-api-key "probe-$(openssl rand -hex 16)" \
        --acl-config "$W/state/acl.json5" --acl-storage-dir-prefix "$W/state/acl" --acl-reload-fake --cert-sign-fake \
        > "$d/log" 2>&1 &
    pid=$!
    PIDS="$PIDS $pid"
    # The NetBird poll starts about 5 s after serve, the audit tail 8 s after.
    while [ "$i" -lt 300 ]; do
        grep -q '"netbird poll' "$d/log" 2>/dev/null && grep -q '"audit tail' "$d/log" 2>/dev/null && break
        kill -0 "$pid" 2>/dev/null || break
        sleep 0.1
        i=$((i + 1))
    done
    stop "$pid"
}
# hopresult <collector file> <request regex> <log message>: "connected",
# "refused: <the portal's TLS error>" or "none: <why>".
hopresult() {
    local err
    err="$(grep -m1 "\"msg\":\"$3\"" "$W/c-$NAME/log" | sed 's/.*"err":"//; s/"[,}].*//')"
    if grep -Eq "$2" "$1"; then
        echo "connected"
    elif printf '%s\n' "$err" | grep -Eq 'tls: |x509: '; then
        echo "refused: $err"
    elif [ -n "$err" ] && ! grep -q 'alert' "$1"; then
        echo "none: the handshake completed ($(printf '%s' "$err" | cut -c1-80))"
    else
        echo "none: ${err:-no attempt logged}"
    fi
}
clientrun() { # <name> <server kind: go|openssl> <server args...>
    local kind="$2" d="$W/c-$1" p1 p2 a1 a2
    NAME="$1"
    shift 2
    mkdir -p "$d"
    case "$kind" in
        go)
            "$W/tlsprobe" portal -addr-file "$d/nb.addr" "$@" > "$d/nb" 2>&1 &
            p1=$!
            "$W/tlsprobe" portal -addr-file "$d/s3.addr" "$@" > "$d/s3" 2>&1 &
            p2=$!
            PIDS="$PIDS $p1 $p2"
            waitfor "$d/nb.addr" . 10 && waitfor "$d/s3.addr" . 10 \
                || { NB_RESULT="none: stand-in did not start"; S3_RESULT="$NB_RESULT"; stop "$p1"; stop "$p2"; return; }
            a1="$(cat "$d/nb.addr")"
            a2="$(cat "$d/s3.addr")"
            ;;
        openssl)
            a1="127.0.0.1:$("$W/tlsprobe" freeport)"
            a2="127.0.0.1:$("$W/tlsprobe" freeport)"
            openssl s_server -accept "$a1" -www "$@" > "$d/nb" 2>&1 < /dev/null &
            p1=$!
            openssl s_server -accept "$a2" -www "$@" > "$d/s3" 2>&1 < /dev/null &
            p2=$!
            PIDS="$PIDS $p1 $p2"
            waitfor "$d/nb" ACCEPT 10 && waitfor "$d/s3" ACCEPT 10 \
                || { NB_RESULT="none: openssl s_server did not start"; S3_RESULT="$NB_RESULT"; stop "$p1"; stop "$p2"; return; }
            ;;
    esac
    runp "$d" "https://$a1" "https://$a2"
    NB_RESULT="$(hopresult "$d/nb" '^request GET /api/peers' 'netbird poll failed')"
    S3_RESULT="$(hopresult "$d/s3" '^request GET /audit-integrity' 'audit tail failed')"
    stop "$p1"
    stop "$p2"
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
for pair in "portal:$BIN" "store-migrate:$MIG"; do
    name="${pair%%:*}"
    BI="$(go version -m "${pair#*:}" 2>/dev/null)"
    if printf '%s\n' "$BI" | grep -qx "	build	GOFIPS140=$MODULE"; then
        pass "module: $name: build setting GOFIPS140=$MODULE (go version -m)"
    else
        fail "module: $name: build setting GOFIPS140=$MODULE (go version -m: $(printf '%s\n' "$BI" | grep -m1 GOFIPS140 || echo none))"
    fi
    if printf '%s\n' "$BI" | grep -E '^	build	DefaultGODEBUG=' | grep -qE '(=|,)fips140=only(,|$)'; then
        pass "module: $name: the binary's default GODEBUG carries fips140=only (go version -m)"
    else
        fail "module: $name: the binary's default GODEBUG carries fips140=only"
    fi
done
clientrun approved go -cert "$W/server.crt" -key "$W/server.key" -groups P-256
LINE="$(grep -m1 'FIPS 140-3:' "$W/c-approved/log" | sed 's/.*"msg":"//; s/".*//')"
if printf '%s\n' "$LINE" | grep -q "GOFIPS140=$MODULE), fips140 enabled=true enforced=true"; then
    pass "module: the running portal runs the module in FIPS mode, enforced ($LINE)"
else
    fail "module: the running portal runs the module in FIPS mode, enforced (log: ${LINE:-no FIPS line})"
fi
if grep -q '"msg":"portal listening"' "$W/c-approved/log"; then
    pass "module: the running portal opens its registry on Postgres with SCRAM-SHA-256 (portal listening)"
else
    fail "module: the running portal opens its registry on Postgres with SCRAM-SHA-256 ($(grep -m1 '"serve failed"' "$W/c-approved/log" | cut -c1-160))"
fi
GODEBUG=fips140=off "$BIN" version > "$W/off-portal" 2>&1
if grep -q 'not in FIPS mode' "$W/off-portal"; then
    pass "module: portal refuses to start with GODEBUG=fips140=off (the Go Cryptographic Module is not in FIPS mode)"
else
    fail "module: portal refuses to start with GODEBUG=fips140=off (it started)"
fi
GODEBUG=fips140=off "$MIG" > "$W/off-mig" 2>&1
if grep -q 'not in FIPS mode' "$W/off-mig"; then
    pass "module: store-migrate refuses to start with GODEBUG=fips140=off (the Go Cryptographic Module is not in FIPS mode)"
else
    fail "module: store-migrate refuses to start with GODEBUG=fips140=off (it started)"
fi

# --- approved -------------------------------------------------------------------
na "approved: served hop, the portal listener and problem pages (served hop is plain HTTP until row 7)"
approved() { # <hop> <result> <collector file>
    local hs
    hs="$(grep -m1 '^handshake ' "$3")"
    if [ "$2" = connected ] && printf '%s\n' "$hs" | grep -qE '^handshake TLS 1\.3 TLS_AES_(128_GCM_SHA256|256_GCM_SHA384) P-256$'; then
        pass "approved: $1: the portal reaches a server it verifies (${hs#handshake }; $(grep -m1 '^request ' "$3" | cut -d' ' -f2-3 | sed 's/?.*//'))"
    else
        fail "approved: $1: the portal reaches a server it verifies (${hs:-no handshake}; $2)"
    fi
}
approved "$NB" "$NB_RESULT" "$W/c-approved/nb"
na "approved: $NB: client certificate (the portal presents none; it sends a bearer token over the verified TLS)"
approved "$S3" "$S3_RESULT" "$W/c-approved/s3"
na "approved: $S3: client certificate (the portal presents none; it signs each request with the storage access key)"
na "approved: Kratos admin client hop (plain HTTP until Kratos's ports get TLS, row 7)"
na "approved: Zenoh REST client hop (plain HTTP until row 10)"
na "approved: Prometheus client hop (plain HTTP until row 10)"
na "approved: notify console client hop (plain HTTP until row 10)"
na "approved: Postgres client hop (database hop: hop-web-pg lane)"

# --- refused --------------------------------------------------------------------
na "refused: served hop, the portal listener and problem pages (served hop is plain HTTP until row 7)"
refusedline() { # <hop> <what> <result> <collector file>
    local ev
    case "$3" in
        refused:*)
            ev="$(alertof "$(cat "$4")")"
            pass "refused: $1: the portal does not connect to a server offering $2 (server: ${ev:-no detail}; portal: $(printf '%s' "${3#refused: }" | sed 's/.*: //'))"
            ;;
        connected) fail "refused: $1: the portal does not connect to a server offering $2 (it connected)" ;;
        *) fail "refused: $1: the portal does not connect to a server offering $2 (${3#none: })" ;;
    esac
}
clientrefused() { # <name> <what> <s_server args...>
    local name="$1" what="$2"
    shift 2
    clientrun "$name" openssl -cert "$W/server.crt" -key "$W/server.key" "$@"
    refusedline "$NB" "$what" "$NB_RESULT" "$W/c-$name/nb"
    refusedline "$S3" "$what" "$S3_RESULT" "$W/c-$name/s3"
}
clientrefused c13 "only TLS 1.3 TLS_CHACHA20_POLY1305_SHA256" -tls1_3 -ciphersuites TLS_CHACHA20_POLY1305_SHA256
clientrefused c12 "only TLS 1.2 ECDHE-ECDSA-CHACHA20-POLY1305" -tls1_2 -cipher ECDHE-ECDSA-CHACHA20-POLY1305
clientrefused x25519 "only X25519 key exchange" -tls1_3 -groups X25519
clientrun stranger go -cert "$W/stranger.crt" -key "$W/stranger.key"
strangerline() { # <hop> <result> <collector file> <what verifies>
    local alert
    alert="$(grep -m1 -o 'remote error: tls: [a-z ]*' "$3")"
    case "$2" in
        refused:*x509*|refused:*certificate*)
            pass "refused: $1: the portal does not connect to a server whose certificate $4 does not verify (portal sent: ${alert#remote error: tls: }; $(printf '%s' "$2" | sed 's/.*: //'))" ;;
        *) fail "refused: $1: the portal does not connect to a server whose certificate $4 does not verify (${2#none: })" ;;
    esac
}
strangerline "$NB" "$NB_RESULT" "$W/c-stranger/nb" "the trust store"
strangerline "$S3" "$S3_RESULT" "$W/c-stranger/s3" "the audit storage CA bundle"
mkdir -p "$W/c-http"
NAME=http
runp "$W/c-http" "https://127.0.0.1:9" "http://127.0.0.1:9"
if grep -q '"msg":"invalid audit storage TLS configuration"' "$W/c-http/log" && ! grep -q '"msg":"portal listening"' "$W/c-http/log"; then
    pass "refused: $S3: serve refuses to start with an http:// audit storage endpoint ($(grep -m1 -o 'storage endpoint must be an HTTPS authority' "$W/c-http/log"))"
else
    fail "refused: $S3: serve refuses to start with an http:// audit storage endpoint (it started)"
fi

# --- group (ADR 1305 decision 5) ------------------------------------------------
na "group: served hop, the portal listener and problem pages (served hop is plain HTTP until row 7)"
clientrun default go -cert "$W/server.crt" -key "$W/server.key"
cp "$W/c-default/nb" "$W/default-nb"
cp "$W/c-default/s3" "$W/default-s3"
DEF_NB="$NB_RESULT"
DEF_S3="$S3_RESULT"
clientrun pq go -cert "$W/server.crt" -key "$W/server.key" -groups SecP256r1MLKEM768
groups() { # <hop> <default result> <default collector> <pq result> <pq collector>
    local hs offered first
    hs="$(grep -m1 '^handshake ' "$3")"
    if [ "$2" = connected ] && printf '%s\n' "$hs" | grep -q '^handshake TLS 1\.3 [A-Z0-9_]* X25519MLKEM768$'; then
        pass "group: $1: the portal ends on X25519MLKEM768 against a Go-default server (step 1: clients unchanged) (${hs#handshake })"
    else
        fail "group: $1: the portal ends on X25519MLKEM768 against a Go-default server (step 1: clients unchanged) (${hs:-no handshake}; $2)"
    fi
    offered="$(grep -m1 '^offered ' "$3")"
    first="${offered#offered }"
    first="${first%%,*}"
    if [ -z "$first" ]; then
        fail "group: $1: the portal offers SecP256r1MLKEM768 first (the stand-in recorded no offered groups)"
    elif [ "$first" = SecP256r1MLKEM768 ]; then
        pass "group: $1: the portal offers SecP256r1MLKEM768 first (${offered})"
    else
        na "group: $1: the portal offers SecP256r1MLKEM768 first (designed: ADR 1305 step 2)"
    fi
    hs="$(grep -m1 '^handshake ' "$5")"
    if [ "$4" = connected ] && printf '%s\n' "$hs" | grep -q ' SecP256r1MLKEM768$'; then
        pass "group: $1: the portal ends on SecP256r1MLKEM768 with a server accepting only that group (${hs#handshake })"
    else
        fail "group: $1: the portal ends on SecP256r1MLKEM768 with a server accepting only that group (${hs:-no handshake}; $4)"
    fi
}
groups "$NB" "$DEF_NB" "$W/default-nb" "$NB_RESULT" "$W/c-pq/nb"
groups "$S3" "$DEF_S3" "$W/default-s3" "$S3_RESULT" "$W/c-pq/s3"

if [ "$FAILS" -eq 0 ]; then
    echo "goat-zenoh-portal probe: every part passed"
    exit 0
fi
echo "goat-zenoh-portal probe: $FAILS part(s) failed"
exit 1
