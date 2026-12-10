#!/usr/bin/env bash
# Probe for snitch on the Go Cryptographic Module (row 8 of
# docs/design/validated-encryption-every-hop.md), in the shared probe format of
# that document's section 2: one line per check, parts in the order module,
# approved, refused, group.
#
# Usage: ops/snitch/tests/probe.sh <snitch binary>
#
# CI mode: the probe runs the binary itself on 127.0.0.1. It checks the module
# and the collector hop:
#   served   `snitch serve`, the collector: plain HTTP until row 10: N/A.
#   client   `snitch probe` reporting to the collector (--collector,
#            SNITCH_COLLECTOR). An https:// collector dials TLS, verifying the
#            collector against the system roots, with the probe key as a bearer
#            token and no client certificate; an http:// collector dials plain.
#            The client-hop PASS lines hold for https:// collectors only. The
#            probe points SSL_CERT_FILE at its own CA and stands in for the
#            collector: ops/goat-pod-api/tests/tlsprobe for the approved
#            handshake, the unverifiable certificate and the groups, openssl
#            s_server for the cipher and group refusals.
#
# Parts:
#   module    the binary carries GOFIPS140=v1.0.0-c2097c7c and a default GODEBUG
#             of fips140=only; a running probe logs FIPS mode, enforced; snitch
#             refuses to start with GODEBUG=fips140=off.
#   approved  collector client hop: TLS 1.3 on P-256 to a collector it verifies.
#   refused   collector client hop: no report to a collector offering only TLS
#             1.3 ChaCha20, only TLS 1.2 ChaCha20 or only X25519, nor to one
#             whose certificate the trust store does not verify.
#   group     ADR 1305 decision 5. Step 1 (clients unchanged): the probe ends on
#             X25519MLKEM768 against a Go-default collector, and on
#             SecP256r1MLKEM768 with a collector accepting only that group.
#             Step 2: the probe offers SecP256r1MLKEM768 first; until it does,
#             that line is N/A (designed: ADR 1305 step 2).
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
    echo "usage: probe.sh <snitch binary>" >&2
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
# --- the collector stand-in (goat-pod-api's FIPS client and stand-in portal) --
( cd "$HERE/../../goat-pod-api" && GOFIPS140="$MODULE" CGO_ENABLED=0 go build -o "$W/tlsprobe" ./tests/tlsprobe ) \
    || { echo "probe.sh: building the stand-in failed" >&2; exit 2; }

# --- throwaway PKI: the CA in the probe's trust store, and one it lacks ------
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

# --- one probe cycle: `snitch probe --interval 0` reporting to a collector stand-in. ---
# SNITCH_PROBE_DISABLED (the per-peer kill switch) makes the cycle a heartbeat: no
# measurement runs, and the one request is the report POST to the collector.
# Leaves $W/c-<name>/{log,collector}. CLIENT_RESULT: "reported", "refused: <the
# probe's TLS error>", or "none: <why>".
clientrun() { # <name> <collector kind: go|openssl> <collector args...>
    local name="$1" kind="$2" d="$W/c-$1" addr ppid pid line i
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
    env SSL_CERT_FILE="$W/trust.crt" SNITCH_PROBE_DISABLED=probe \
        "$BIN" probe --interval 0 --collector "https://$addr" --probe-key probe-key > "$d/log" 2>&1 &
    pid=$!
    PIDS="$PIDS $pid"
    i=0
    while [ "$i" -lt 400 ] && kill -0 "$pid" 2>/dev/null; do
        sleep 0.1
        i=$((i + 1))
    done
    stop "$pid"
    line="$(grep -m1 -E 'tls: |x509: ' "$d/log")"
    if grep -q '^request POST /api/report' "$d/collector"; then
        CLIENT_RESULT="reported"
    elif [ -n "$line" ]; then
        CLIENT_RESULT="refused: $line"
    else
        CLIENT_RESULT="none: $(grep -m1 -vE 'FIPS 140-3' "$d/log" | cut -c1-160)"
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
    pass "module: the running probe runs the module in FIPS mode, enforced ($LINE)"
else
    fail "module: the running probe runs the module in FIPS mode, enforced (log: ${LINE:-no FIPS line})"
fi
mkdir -p "$W/off"
env GODEBUG=fips140=off SNITCH_PROBE_DISABLED=probe "$BIN" probe --interval 0 --collector "https://127.0.0.1:$("$W/tlsprobe" freeport)" \
    > "$W/off/log" 2>&1
OFFRC=$?
if [ "$OFFRC" -eq 2 ] && grep -q 'not in FIPS mode' "$W/off/log"; then
    pass "module: snitch refuses to start with GODEBUG=fips140=off (exit 2: $(grep -m1 -o 'the Go Cryptographic Module is not in FIPS mode' "$W/off/log"))"
else
    fail "module: snitch refuses to start with GODEBUG=fips140=off (exit $OFFRC)"
fi

# --- approved -------------------------------------------------------------------
na "approved: served hop, the collector (served hop is plain HTTP until row 10)"
HS="$(grep -m1 '^handshake ' "$W/c-approved/collector")"
if [ "$CLIENT_RESULT" = reported ] && printf '%s\n' "$HS" | grep -qE '^handshake TLS 1\.3 TLS_AES_(128_GCM_SHA256|256_GCM_SHA384) P-256$'; then
    pass "approved: collector client hop: the probe reports to a collector it verifies against the trust store (${HS#handshake }; POST /api/report)"
else
    fail "approved: collector client hop: the probe reports to a collector it verifies against the trust store (${HS:-no handshake}; $CLIENT_RESULT)"
fi
na "approved: client certificate (the probe presents none; it sends the probe key as a bearer token)"
na "approved: collector client hop with an http:// collector (it dials plain HTTP; the client-hop PASS lines hold for https:// collectors only)"

# --- refused --------------------------------------------------------------------
na "refused: served hop, the collector (served hop is plain HTTP until row 10)"
clientrefused() { # <name> <what> <s_server args...>
    local name="$1" what="$2" ev
    shift 2
    clientrun "$name" openssl -cert "$W/collector.crt" -key "$W/collector.key" "$@"
    case "$CLIENT_RESULT" in
        refused:*)
            ev="$(alertof "$(cat "$W/c-$name/collector")")"
            pass "refused: collector client hop: the probe does not report to a collector offering $what (collector: ${ev:-no detail}; probe: $(printf '%s' "${CLIENT_RESULT#refused: }" | sed 's/.*: //'))"
            ;;
        *)
            # s_server -www answers a POST with no report endpoint: a report that
            # completed the handshake fails on the reply, and s_server records no alert.
            if ! grep -q 'alert' "$W/c-$name/collector" && grep -q 'post report:' "$W/c-$name/log"; then
                fail "refused: collector client hop: the probe does not report to a collector offering $what (the handshake completed)"
            else
                fail "refused: collector client hop: the probe does not report to a collector offering $what ($CLIENT_RESULT)"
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
        pass "refused: collector client hop: the probe does not report to a collector whose certificate the trust store does not verify (the probe sent: ${ALERT#remote error: tls: }; $(printf '%s' "$CLIENT_RESULT" | sed 's/.*: //'))" ;;
    *) fail "refused: collector client hop: the probe does not report to a collector whose certificate the trust store does not verify ($CLIENT_RESULT)" ;;
esac

# --- group (ADR 1305 decision 5) ------------------------------------------------
na "group: served hop, the collector (served hop is plain HTTP until row 10)"
clientrun default go -cert "$W/collector.crt" -key "$W/collector.key"
HS="$(grep -m1 '^handshake ' "$W/c-default/collector")"
if [ "$CLIENT_RESULT" = reported ] && printf '%s\n' "$HS" | grep -q '^handshake TLS 1\.3 [A-Z0-9_]* X25519MLKEM768$'; then
    pass "group: the probe ends on X25519MLKEM768 against a Go-default collector (step 1: clients unchanged) (${HS#handshake })"
else
    fail "group: the probe ends on X25519MLKEM768 against a Go-default collector (step 1: clients unchanged) (${HS:-no handshake}; $CLIENT_RESULT)"
fi
OFFERED="$(grep -m1 '^offered ' "$W/c-default/collector")"
FIRST="${OFFERED#offered }"
FIRST="${FIRST%%,*}"
if [ -z "$FIRST" ]; then
    fail "group: client hop: the probe offers SecP256r1MLKEM768 first (the collector stand-in recorded no offered groups)"
elif [ "$FIRST" = SecP256r1MLKEM768 ]; then
    pass "group: client hop: the probe offers SecP256r1MLKEM768 first (${OFFERED})"
else
    na "group: client hop: the probe offers SecP256r1MLKEM768 first (designed: ADR 1305 step 2)"
fi
clientrun pq go -cert "$W/collector.crt" -key "$W/collector.key" -groups SecP256r1MLKEM768
HS="$(grep -m1 '^handshake ' "$W/c-pq/collector")"
if [ "$CLIENT_RESULT" = reported ] && printf '%s\n' "$HS" | grep -q ' SecP256r1MLKEM768$'; then
    pass "group: client hop: the probe ends on SecP256r1MLKEM768 with a collector accepting only that group (${HS#handshake })"
else
    fail "group: client hop: the probe ends on SecP256r1MLKEM768 with a collector accepting only that group (${HS:-no handshake}; $CLIENT_RESULT)"
fi

if [ "$FAILS" -eq 0 ]; then
    echo "snitch probe: every part passed"
    exit 0
fi
echo "snitch probe: $FAILS part(s) failed"
exit 1
