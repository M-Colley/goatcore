#!/usr/bin/env bash
# Probe for advisory-watch on the Go Cryptographic Module, in the shared probe format of
# docs/design/validated-encryption-every-hop.md section 2: one line per check, parts in
# the order module, approved, refused, group.
#
# Usage: ops/advisory-watch/tests/probe.sh <advisory-watch binary>
#
# advisory-watch has client hops only, and every one goes through the single
# http.Client main.go builds: GitHub (ADVISORY_WATCH_GITHUB_API), OSV, CISA's known
# exploited list and Alertmanager. A run's first request is a GET of the repository tree
# from GitHub, so the probe points ADVISORY_WATCH_GITHUB_API at a stand-in and reads that
# one request. SSL_CERT_FILE is the probe's own CA. Stand-ins:
# ops/goat-pod-api/tests/tlsprobe for the approved handshake, the unverifiable
# certificate and the groups, openssl s_server for the cipher and group refusals.
#
# Parts:
#   module    the binary carries GOFIPS140=v1.0.0-c2097c7c and a default GODEBUG of
#             fips140=only; it refuses to start with GODEBUG=fips140=off.
#   approved  client hop: TLS 1.3 on P-256 to a server it verifies.
#   refused   client hop: no request to a server offering only TLS 1.3 ChaCha20, only
#             TLS 1.2 ChaCha20 or only X25519, nor to one whose certificate the trust
#             store does not verify.
#   group     ADR 1305 decision 5. Step 1 (clients unchanged): advisory-watch ends on
#             X25519MLKEM768 against a Go-default server, and on SecP256r1MLKEM768 with a
#             server accepting only that group. Step 2: advisory-watch offers
#             SecP256r1MLKEM768 first; until it does, that line is N/A (designed: ADR 1305
#             step 2).
#
# PROBE_KEEP=1 keeps the work directory (logs, openssl output) for a reader.
#
# Needs: go (to read build settings and build the stand-in), openssl 3, bash 3.2.
# Exit 0 when every check passed, 1 when one failed, 2 on bad arguments.
set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
MODULE="v1.0.0-c2097c7c"

BIN="${1:-}"
if [ -z "$BIN" ] || [ "$#" -ne 1 ]; then
    echo "usage: probe.sh <advisory-watch binary>" >&2
    exit 2
fi
[ -x "$BIN" ] || { echo "probe.sh: $BIN is not an executable file" >&2; exit 2; }
case "$BIN" in /*) ;; *) BIN="$(pwd)/$BIN" ;; esac

W="$(mktemp -d)"
FAILS=0
PIDS=""

pass() { printf 'PASS  %s\n' "$*"; }
fail() { printf 'FAIL  %s\n' "$*"; FAILS=$((FAILS + 1)); }
na() { printf 'N/A   %s\n' "$*"; }

cleanup() {
    for p in $PIDS; do kill "$p" 2>/dev/null; done
    wait 2>/dev/null
    if [ -n "${PROBE_KEEP:-}" ]; then
        echo "probe.sh: work directory kept: $W" >&2
    else
        rm -rf "$W"
    fi
}
trap cleanup EXIT

# --- the server stand-in (goat-pod-api's FIPS stand-in portal) ------------------------
( cd "$HERE/../../goat-pod-api" && GOFIPS140="$MODULE" CGO_ENABLED=0 go build -o "$W/tlsprobe" ./tests/tlsprobe ) \
    || { echo "probe.sh: building the stand-in failed" >&2; exit 2; }

# --- throwaway PKI: the CA in advisory-watch's trust store, and one it lacks -----------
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
mkca trust server-ca
mkca otherca other-ca
mkcert server trust
mkcert stranger otherca
chmod 600 "$W"/*.key
printf 'probe-token\n' > "$W/token"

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

# --- one advisory-watch run against a server stand-in -------------------------------
# Leaves $W/c-<name>/{log,server}. CLIENT_RESULT: "requested" (the stand-in saw its GET),
# "refused: <advisory-watch's TLS error>", or "none: <why>".
awrun() { # <dir> <github api> [env...]
    local d="$1" api="$2"
    shift 2
    env SSL_CERT_FILE="$W/trust.crt" ADVISORY_WATCH_REPO=probe/probe ADVISORY_WATCH_TOKEN_FILE="$W/token" \
        ADVISORY_WATCH_ALERTMANAGER_URL="https://127.0.0.1:9" ADVISORY_WATCH_GITHUB_API="$api" "$@" \
        timeout 30 "$BIN" -dry-run > "$d/log" 2>&1
    echo "$?" > "$d/exit"
}
clientrun() { # <name> <server kind: go|openssl> <server args...>
    local name="$1" kind="$2" d="$W/c-$1" addr ppid line
    shift 2
    mkdir -p "$d"
    case "$kind" in
        go)
            "$W/tlsprobe" portal -addr-file "$d/addr" "$@" > "$d/server" 2>&1 &
            ppid=$!
            waitfor "$d/addr" . 10 || { CLIENT_RESULT="none: server stand-in did not start"; stop "$ppid"; return; }
            addr="$(cat "$d/addr")"
            ;;
        openssl)
            addr="127.0.0.1:$("$W/tlsprobe" freeport)"
            openssl s_server -accept "$addr" -www "$@" > "$d/server" 2>&1 < /dev/null &
            ppid=$!
            waitfor "$d/server" ACCEPT 10 || { CLIENT_RESULT="none: openssl s_server did not start"; stop "$ppid"; return; }
            ;;
    esac
    PIDS="$PIDS $ppid"
    awrun "$d" "https://$addr"
    line="$(grep -m1 -E 'tls: |x509: ' "$d/log")"
    if grep -q '^request GET /repos/probe/probe/' "$d/server"; then
        CLIENT_RESULT="requested"
    elif [ -n "$line" ]; then
        CLIENT_RESULT="refused: $line"
    else
        CLIENT_RESULT="none: exit $(cat "$d/exit"): $(head -1 "$d/log" | cut -c1-160)"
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

# --- module ---------------------------------------------------------------------------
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
mkdir -p "$W/off"
awrun "$W/off" "https://127.0.0.1:9" GODEBUG=fips140=off
if [ "$(cat "$W/off/exit")" = 2 ] && grep -q 'not in FIPS mode' "$W/off/log"; then
    pass "module: advisory-watch refuses to start with GODEBUG=fips140=off (exit 2: $(grep -m1 -o 'the Go Cryptographic Module is not in FIPS mode' "$W/off/log"))"
else
    fail "module: advisory-watch refuses to start with GODEBUG=fips140=off (exit $(cat "$W/off/exit"): $(head -1 "$W/off/log" | cut -c1-120))"
fi

# --- approved -------------------------------------------------------------------------
na "approved: served hop (advisory-watch serves nothing)"
clientrun approved go -cert "$W/server.crt" -key "$W/server.key" -groups P-256
HS="$(grep -m1 '^handshake ' "$W/c-approved/server")"
if [ "$CLIENT_RESULT" = requested ] && printf '%s\n' "$HS" | grep -qE '^handshake TLS 1\.3 TLS_AES_(128_GCM_SHA256|256_GCM_SHA384) P-256$'; then
    pass "approved: client hop: advisory-watch reads from a server it verifies against its trust store (${HS#handshake }; GET of the repository tree)"
else
    fail "approved: client hop: advisory-watch reads from a server it verifies against its trust store (${HS:-no handshake}; $CLIENT_RESULT)"
fi
na "approved: client certificate (advisory-watch presents none; GitHub takes a token)"

# --- refused --------------------------------------------------------------------------
na "refused: served hop (advisory-watch serves nothing)"
clientrefused() { # <name> <what> <s_server args...>
    local name="$1" what="$2" ev
    shift 2
    clientrun "$name" openssl -cert "$W/server.crt" -key "$W/server.key" "$@"
    case "$CLIENT_RESULT" in
        refused:*)
            ev="$(alertof "$(cat "$W/c-$name/server")")"
            pass "refused: client hop: advisory-watch sends no request to a server offering $what (server: ${ev:-no detail}; advisory-watch: $(printf '%s' "${CLIENT_RESULT#refused: }" | sed 's/.*: //'))"
            ;;
        *) fail "refused: client hop: advisory-watch sends no request to a server offering $what ($CLIENT_RESULT)" ;;
    esac
}
clientrefused c13 "only TLS 1.3 TLS_CHACHA20_POLY1305_SHA256" -tls1_3 -ciphersuites TLS_CHACHA20_POLY1305_SHA256
clientrefused c12 "only TLS 1.2 ECDHE-ECDSA-CHACHA20-POLY1305" -tls1_2 -cipher ECDHE-ECDSA-CHACHA20-POLY1305
clientrefused x25519 "only X25519 key exchange" -tls1_3 -groups X25519
clientrun stranger go -cert "$W/stranger.crt" -key "$W/stranger.key"
ALERT="$(grep -m1 -o 'remote error: tls: [a-z ]*' "$W/c-stranger/server")"
case "$CLIENT_RESULT" in
    refused:*x509*|refused:*certificate*)
        pass "refused: client hop: advisory-watch sends no request to a server whose certificate its trust store does not verify (advisory-watch sent: ${ALERT#remote error: tls: }; $(printf '%s' "$CLIENT_RESULT" | sed 's/.*: //'))" ;;
    *) fail "refused: client hop: advisory-watch sends no request to a server whose certificate its trust store does not verify ($CLIENT_RESULT)" ;;
esac

# --- group (ADR 1305 decision 5) ------------------------------------------------------
na "group: served hop (advisory-watch serves nothing)"
clientrun default go -cert "$W/server.crt" -key "$W/server.key"
HS="$(grep -m1 '^handshake ' "$W/c-default/server")"
if [ "$CLIENT_RESULT" = requested ] && printf '%s\n' "$HS" | grep -q '^handshake TLS 1\.3 [A-Z0-9_]* X25519MLKEM768$'; then
    pass "group: advisory-watch ends on X25519MLKEM768 against a Go-default server (step 1: clients unchanged) (${HS#handshake })"
else
    fail "group: advisory-watch ends on X25519MLKEM768 against a Go-default server (step 1: clients unchanged) (${HS:-no handshake}; $CLIENT_RESULT)"
fi
OFFERED="$(grep -m1 '^offered ' "$W/c-default/server")"
FIRST="${OFFERED#offered }"
FIRST="${FIRST%%,*}"
if [ -z "$FIRST" ]; then
    fail "group: client hop: advisory-watch offers SecP256r1MLKEM768 first (the server stand-in recorded no offered groups)"
elif [ "$FIRST" = SecP256r1MLKEM768 ]; then
    pass "group: client hop: advisory-watch offers SecP256r1MLKEM768 first (${OFFERED})"
else
    na "group: client hop: advisory-watch offers SecP256r1MLKEM768 first (designed: ADR 1305 step 2)"
fi
clientrun pq go -cert "$W/server.crt" -key "$W/server.key" -groups SecP256r1MLKEM768
HS="$(grep -m1 '^handshake ' "$W/c-pq/server")"
if [ "$CLIENT_RESULT" = requested ] && printf '%s\n' "$HS" | grep -q ' SecP256r1MLKEM768$'; then
    pass "group: client hop: advisory-watch ends on SecP256r1MLKEM768 with a server accepting only that group (${HS#handshake })"
else
    fail "group: client hop: advisory-watch ends on SecP256r1MLKEM768 with a server accepting only that group (${HS:-no handshake}; $CLIENT_RESULT)"
fi

if [ "$FAILS" -eq 0 ]; then
    echo "advisory-watch probe: every part passed"
    exit 0
fi
echo "advisory-watch probe: $FAILS part(s) failed"
exit 1
