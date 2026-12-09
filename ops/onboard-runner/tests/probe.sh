#!/usr/bin/env bash
# Probe for onboard-runner on the Go Cryptographic Module (row 8 of
# docs/design/validated-encryption-every-hop.md), in the shared probe format of
# that document's section 2: one line per check, parts in the order module,
# approved, refused, group.
#
# Usage: ops/onboard-runner/tests/probe.sh <onboard-runner binary>
#
# CI mode: the probe runs the binary itself (--once --dry-run), on 127.0.0.1,
# with a throwaway SPIFFE PKI. onboard-runner serves no listener, so its served
# parts are N/A. Its client hop is the onboarding-contract leg to goat-id-console
# in SPIFFE mutual TLS (ONBOARD_MTLS_ENABLED, ops/onboard-runner/mtls.go):
# the runner presents its SVID and accepts the console only when the SPIRE bundle
# verifies its certificate and its SPIFFE ID is expected. The probe stands in for
# the console: ops/goat-pod-api/tests/tlsprobe for the approved handshake and the
# groups, openssl s_server for the refusals.
#
# Parts:
#   module    the binary carries GOFIPS140=v1.0.0-c2097c7c and a default GODEBUG
#             of fips140=only; the running process logs FIPS mode; it refuses to
#             start with GODEBUG=fips140=off.
#   approved  client hop: TLS 1.3 on P-256 to a console it verifies, with the
#             runner's SVID as the client certificate.
#   refused   client hop: no connection to a console offering only TLS 1.3
#             ChaCha20, only TLS 1.2 ChaCha20 or only X25519, nor to one whose
#             certificate the bundle does not verify or whose SPIFFE ID is not
#             expected.
#   group     ADR 1305 decision 5 step 2: the runner offers SecP256r1MLKEM768
#             first and does not offer X25519MLKEM768; it ends on
#             SecP256r1MLKEM768 against a Go-default console and with a console
#             accepting only that group.
#
# PROBE_KEEP=1 keeps the work directory (logs, openssl output) for a reader.
#
# Needs: go (to read build settings and build the stand-in), openssl 3, bash
# 3.2. Exit 0 when every check passed, 1 when one failed, 2 on bad arguments.
set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
MODULE="v1.0.0-c2097c7c"
TD="spiffe://probe.test"

BIN="${1:-}"
if [ -z "$BIN" ] || [ "$#" -ne 1 ]; then
    echo "usage: probe.sh <onboard-runner binary>" >&2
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

# --- the console stand-in (goat-pod-api's FIPS client and stand-in portal) ----
( cd "$HERE/../../goat-pod-api" && GOFIPS140="$MODULE" CGO_ENABLED=0 go build -o "$W/tlsprobe" ./tests/tlsprobe ) \
    || { echo "probe.sh: building the stand-in failed" >&2; exit 2; }

# --- throwaway SPIFFE PKI: the SPIRE bundle CA (runner and console SVIDs) and a
# CA the bundle does not hold ---------------------------------------------------
mkca() { # <name> <cn>
    openssl genpkey -algorithm EC -pkeyopt ec_paramgen_curve:P-256 -out "$W/$1.key" 2>/dev/null
    openssl req -x509 -new -key "$W/$1.key" -subj "/CN=$2" -days 2 -out "$W/$1.crt" \
        -addext basicConstraints=critical,CA:TRUE -addext keyUsage=critical,keyCertSign,cRLSign 2>/dev/null
    [ -s "$W/$1.crt" ] || { echo "probe.sh: minting $1 failed" >&2; exit 2; }
}
mksvid() { # <name> <SPIFFE ID> <signing CA>
    openssl genpkey -algorithm EC -pkeyopt ec_paramgen_curve:P-256 -out "$W/$1.key" 2>/dev/null
    openssl req -new -key "$W/$1.key" -subj "/CN=$1" -out "$W/$1.csr" 2>/dev/null
    printf 'subjectAltName=URI:%s\nextendedKeyUsage=serverAuth,clientAuth\nkeyUsage=critical,digitalSignature\n' "$2" > "$W/$1.ext"
    openssl x509 -req -in "$W/$1.csr" -CA "$W/$3.crt" -CAkey "$W/$3.key" -CAcreateserial \
        -days 2 -extfile "$W/$1.ext" -out "$W/$1.crt" 2>/dev/null
    [ -s "$W/$1.crt" ] || { echo "probe.sh: minting $1 failed" >&2; exit 2; }
}
mkca bundle spire-bundle
mkca otherca other-ca
mksvid runner "$TD/onboard-runner" bundle
mksvid console "$TD/goat-id-console" bundle
mksvid stranger "$TD/goat-id-console" otherca
mksvid impostor "$TD/not-the-console" bundle
chmod 600 "$W"/*.key

# --- one runner pass: start a console stand-in, run the runner once, stop -----
# Leaves $W/c-<name>/{log,console}. CLIENT_RESULT: "connected",
# "refused: <the runner's TLS error>", or "none: <why>".
runonce() { # <dir> <console address> [env...]
    local d="$1" addr="$2"
    shift 2
    env ONBOARD_MTLS_ENABLED=1 ONBOARD_MTLS_CERT_FILE="$W/runner.crt" ONBOARD_MTLS_KEY_FILE="$W/runner.key" \
        ONBOARD_MTLS_BUNDLE_FILE="$W/bundle.crt" ONBOARD_MTLS_SERVER_ID="$TD/goat-id-console" \
        ONBOARD_API_TOKEN=probe-token "$@" \
        "$BIN" --once --dry-run --onboard "https://$addr" --portal "https://$addr" --repo-root "$d" \
        --http-timeout 10s > "$d/log" 2>&1
}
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
clientrun() { # <name> <console kind: go|openssl> <console args...>
    local name="$1" kind="$2" d="$W/c-$1" addr ppid line
    shift 2
    mkdir -p "$d"
    case "$kind" in
        go)
            "$W/tlsprobe" portal -addr-file "$d/addr" -client-ca "$W/bundle.crt" "$@" > "$d/console" 2>&1 &
            ppid=$!
            waitfor "$d/addr" . 10 || { CLIENT_RESULT="none: console stand-in did not start"; stop "$ppid"; return; }
            addr="$(cat "$d/addr")"
            ;;
        openssl)
            addr="127.0.0.1:$("$W/tlsprobe" freeport)"
            openssl s_server -accept "$addr" -www -Verify 1 -CAfile "$W/bundle.crt" "$@" > "$d/console" 2>&1 < /dev/null &
            ppid=$!
            waitfor "$d/console" ACCEPT 10 || { CLIENT_RESULT="none: openssl s_server did not start"; stop "$ppid"; return; }
            ;;
    esac
    PIDS="$PIDS $ppid"
    runonce "$d" "$addr"
    line="$(grep -m1 -E 'tls: |x509: |mtls: ' "$d/log")"
    if [ -n "$line" ]; then
        CLIENT_RESULT="refused: $(printf '%s' "$line" | sed 's/.*err="\{0,1\}//; s/"$//')"
    elif grep -qE 'HTTP [0-9]{3}|decode approved list' "$d/log"; then
        # The stand-ins answer 404 (tlsprobe) or an HTML status page (s_server):
        # the runner got an HTTP response, so the handshake completed.
        CLIENT_RESULT="connected"
    else
        CLIENT_RESULT="none: $(grep -m1 'level=ERROR' "$d/log" | cut -c1-120)"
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
clientrun approved go -cert "$W/console.crt" -key "$W/console.key" -groups P-256
LINE="$(grep -m1 'FIPS 140-3:' "$W/c-approved/log" | sed 's/.*msg="//; s/"$//')"
if printf '%s\n' "$LINE" | grep -q "GOFIPS140=$MODULE), fips140 enabled=true enforced=true"; then
    pass "module: the running process runs the module in FIPS mode, enforced ($LINE)"
else
    fail "module: the running process runs the module in FIPS mode, enforced (log: ${LINE:-no FIPS line})"
fi
mkdir -p "$W/off"
GODEBUG=fips140=off runonce "$W/off" 127.0.0.1:9
if grep -q 'not in FIPS mode' "$W/off/log"; then
    pass "module: the runner refuses to start with GODEBUG=fips140=off ($(grep -m1 -o 'the Go Cryptographic Module is not in FIPS mode' "$W/off/log"))"
else
    fail "module: the runner refuses to start with GODEBUG=fips140=off (it started)"
fi

# --- approved -------------------------------------------------------------------
na "approved: served hop (onboard-runner serves no listener)"
HS="$(grep -m1 '^handshake ' "$W/c-approved/console")"
if [ "$CLIENT_RESULT" = connected ] && printf '%s\n' "$HS" | grep -qE "^handshake TLS 1\.3 TLS_AES_(128_GCM_SHA256|256_GCM_SHA384) P-256 client $TD/onboard-runner\$" &&
    grep -q '^request GET /api/onboard/proposals' "$W/c-approved/console"; then
    pass "approved: client hop: the runner reaches a console it verifies, presenting its SVID (${HS#handshake })"
else
    fail "approved: client hop: the runner reaches a console it verifies, presenting its SVID (${HS:-no handshake}; $CLIENT_RESULT)"
fi

# --- refused --------------------------------------------------------------------
na "refused: served hop (onboard-runner serves no listener)"
clientrefused() { # <name> <what> <s_server args...>
    local name="$1" what="$2" ev
    shift 2
    clientrun "$name" openssl -cert "$W/console.crt" -key "$W/console.key" "$@"
    case "$CLIENT_RESULT" in
        refused:*)
            ev="$(alertof "$(cat "$W/c-$name/console")")"
            pass "refused: client hop: the runner does not connect to a console offering $what (console: ${ev:-no detail}; runner: $(printf '%s' "${CLIENT_RESULT#refused: }" | sed 's/.*: //'))"
            ;;
        connected) fail "refused: client hop: the runner does not connect to a console offering $what (it connected)" ;;
        *) fail "refused: client hop: the runner does not connect to a console offering $what ($CLIENT_RESULT)" ;;
    esac
}
clientrefused c13 "only TLS 1.3 TLS_CHACHA20_POLY1305_SHA256" -tls1_3 -ciphersuites TLS_CHACHA20_POLY1305_SHA256
clientrefused c12 "only TLS 1.2 ECDHE-ECDSA-CHACHA20-POLY1305" -tls1_2 -cipher ECDHE-ECDSA-CHACHA20-POLY1305
clientrefused x25519 "only X25519 key exchange" -tls1_3 -groups X25519
clientrun stranger go -cert "$W/stranger.crt" -key "$W/stranger.key"
case "$CLIENT_RESULT" in
    refused:*x509*|refused:*certificate*|refused:*mtls*)
        pass "refused: client hop: the runner does not connect to a console whose certificate the bundle does not verify ($(printf '%s' "$CLIENT_RESULT" | sed 's/.*: //'))" ;;
    *) fail "refused: client hop: the runner does not connect to a console whose certificate the bundle does not verify ($CLIENT_RESULT)" ;;
esac
clientrun impostor go -cert "$W/impostor.crt" -key "$W/impostor.key"
case "$CLIENT_RESULT" in
    refused:*mtls*|refused:*SPIFFE*)
        pass "refused: client hop: the runner does not connect to a console whose SPIFFE ID is not expected ($(printf '%s' "$CLIENT_RESULT" | sed 's/.*mtls: //' | cut -c1-100))" ;;
    *) fail "refused: client hop: the runner does not connect to a console whose SPIFFE ID is not expected ($CLIENT_RESULT)" ;;
esac

# --- group (ADR 1305 decision 5) ------------------------------------------------
na "group: served hop (onboard-runner serves no listener)"
clientrun default go -cert "$W/console.crt" -key "$W/console.key"
HS="$(grep -m1 '^handshake ' "$W/c-default/console")"
if [ "$CLIENT_RESULT" = connected ] && printf '%s\n' "$HS" | grep -q '^handshake TLS 1\.3 [A-Z0-9_]* SecP256r1MLKEM768 '; then
    pass "group: client hop: the runner ends on SecP256r1MLKEM768 against a Go-default console (${HS#handshake })"
else
    fail "group: client hop: the runner ends on SecP256r1MLKEM768 against a Go-default console (${HS:-no handshake}; $CLIENT_RESULT)"
fi
OFFERED="$(grep -m1 '^offered ' "$W/c-default/console")"
FIRST="${OFFERED#offered }"
FIRST="${FIRST%%,*}"
if [ -z "$FIRST" ]; then
    fail "group: client hop: runner offers SecP256r1MLKEM768 first (the console stand-in recorded no offered groups)"
elif [ "$FIRST" = SecP256r1MLKEM768 ]; then
    pass "group: client hop: runner offers SecP256r1MLKEM768 first (${OFFERED})"
else
    fail "group: client hop: runner offers SecP256r1MLKEM768 first (${OFFERED})"
fi
case ",${OFFERED#offered }," in
    *,X25519MLKEM768,*) fail "group: client hop: runner does not offer X25519MLKEM768 (${OFFERED})" ;;
    *) pass "group: client hop: runner does not offer X25519MLKEM768 (${OFFERED})" ;;
esac
clientrun pq go -cert "$W/console.crt" -key "$W/console.key" -groups SecP256r1MLKEM768
HS="$(grep -m1 '^handshake ' "$W/c-pq/console")"
if [ "$CLIENT_RESULT" = connected ] && printf '%s\n' "$HS" | grep -q ' SecP256r1MLKEM768 '; then
    pass "group: client hop: the runner ends on SecP256r1MLKEM768 with a console accepting only that group (${HS#handshake })"
else
    fail "group: client hop: the runner ends on SecP256r1MLKEM768 with a console accepting only that group (${HS:-no handshake}; $CLIENT_RESULT)"
fi

if [ "$FAILS" -eq 0 ]; then
    echo "onboard-runner probe: every part passed"
    exit 0
fi
echo "onboard-runner probe: $FAILS part(s) failed"
exit 1
