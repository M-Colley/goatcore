#!/usr/bin/env bash
# Probe for goat-pod-api on the Go Cryptographic Module (row 8 of
# docs/design/validated-encryption-every-hop.md), in the shared probe format
# of that document's section 2: one PASS/FAIL line per check, parts in the
# order module, approved, refused, group.
#
# Usage: ops/goat-pod-api/tests/probe.sh <goat-pod-api binary>
#
# CI mode: the probe starts the binary itself, on 127.0.0.1, with a throwaway
# PKI and state directory, and stops it when done. goat-pod-api has two hops:
#   - served: its local API (mutual when a client certificate is presented;
#     the Gatepost page at / is served without one by design, so a request
#     without a certificate is refused by the /v1 routes with HTTP 401, not by
#     TLS);
#   - client: its agent pulling the pod's generation from the portal (TLS,
#     server certificate verified against portal_ca, bearer token). The probe
#     stands in for the portal: tests/tlsprobe for the approved handshake and
#     the group, openssl s_server for the refusals.
#
# Parts:
#   module    the binary carries GOFIPS140=v1.0.0-c2097c7c and a default
#             GODEBUG of fips140=only; the serving process logs FIPS mode; it
#             refuses to start with GODEBUG=fips140=off.
#   approved  TLS 1.3, TLS_AES_256_GCM_SHA384, P-256, client certificate,
#             server certificate verified, /v1/status answers 200. Client hop:
#             the agent completes TLS 1.3 on P-256 to a portal it verifies.
#   refused   TLS 1.3 ChaCha20 only; TLS 1.2 ChaCha20 only; X25519 only; no
#             client certificate (HTTP 401). Client hop: the agent does not
#             connect to a portal offering only those, nor to a portal whose
#             certificate portal_ca does not verify.
#   group     ADR 1305 decision 5, step 1: a FIPS client offering
#             SecP256r1MLKEM768 first ends on it; the groups accepted before
#             (X25519MLKEM768, P-256) are still accepted; SecP384r1MLKEM1024 is
#             not added. Client hop, step 1 (clients unchanged): the agent
#             ends on X25519MLKEM768 against a Go-default portal, and on
#             SecP256r1MLKEM768 with a portal accepting only that group. Client
#             hop, step 2: the agent offers SecP256r1MLKEM768 first; until it
#             does, that line is N/A (designed: ADR 1305 step 2).
#
# PROBE_KEEP=1 keeps the work directory (logs, openssl output) for a reader.
#
# Needs: go (to read build settings and build tests/tlsprobe), openssl 3,
# bash 3.2. Exit 0 when every check passed, 1 when one failed, 2 on bad
# arguments.
set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
MODULE="v1.0.0-c2097c7c"
SLOT="0123456789abcdef0123456789abcdef"

BIN="${1:-}"
if [ -z "$BIN" ] || [ "$#" -ne 1 ]; then
    echo "usage: probe.sh <goat-pod-api binary>" >&2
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

# --- the FIPS client and stand-in portal -----------------------------------
( cd "$HERE/.." && GOFIPS140="$MODULE" CGO_ENABLED=0 go build -o "$W/tlsprobe" ./tests/tlsprobe ) \
    || { echo "probe.sh: building tests/tlsprobe failed" >&2; exit 2; }
fipsclient() { GODEBUG=fips140=only "$W/tlsprobe" "$@"; }
freeport() { "$W/tlsprobe" freeport; }

# --- throwaway PKI: the pod's CA (pod and user certificates), the portal's CA,
# and a CA the pod does not trust ---------------------------------------------
mkpki() { # <name> <cn> <signing-ca|self>
    local name="$1" cn="$2" ca="$3"
    openssl genpkey -algorithm EC -pkeyopt ec_paramgen_curve:P-256 -out "$W/$name.key" 2>/dev/null
    if [ "$ca" = self ]; then
        openssl req -x509 -new -key "$W/$name.key" -subj "/CN=$cn" -days 2 -out "$W/$name.crt" \
            -addext basicConstraints=critical,CA:TRUE -addext keyUsage=critical,keyCertSign,cRLSign 2>/dev/null
    else
        openssl req -new -key "$W/$name.key" -subj "/CN=$cn" -out "$W/$name.csr" 2>/dev/null
        printf 'subjectAltName=DNS:localhost,IP:127.0.0.1\nextendedKeyUsage=serverAuth,clientAuth\nkeyUsage=critical,digitalSignature\n' > "$W/$name.ext"
        openssl x509 -req -in "$W/$name.csr" -CA "$W/$ca.crt" -CAkey "$W/$ca.key" -CAcreateserial \
            -days 2 -extfile "$W/$name.ext" -out "$W/$name.crt" 2>/dev/null
    fi
    [ -s "$W/$name.crt" ] || { echo "probe.sh: minting $name failed" >&2; exit 2; }
}
mkpki ca pod-ca self
mkpki pod "$SLOT" ca
mkpki user probe-user ca
mkpki portalca portal-ca self
mkpki portal portal portalca
mkpki otherca other-ca self
mkpki stranger portal otherca
echo "probe-token" > "$W/token"
chmod 600 "$W"/*.key "$W/token"

cat > "$W/base.json5" <<EOF
{
  access_control: {
    rules: [
      // @carriage-rules
    ],
    subjects: [
      { id: "pod-peer", cert_common_names: ["$SLOT"] },
      // @carriage-subjects
    ],
    policies: [
      // @carriage-policies
    ],
  },
}
EOF

# --- one pod instance: config, start, stop -----------------------------------
podconf() { # <dir> <listen port> <portal address>
    local d="$1"
    mkdir -p "$d/state"
    cat > "$d/config.json" <<EOF
{
  "pod_slot": "$SLOT",
  "state_dir": "$d/state",
  "portal_url": "https://$3",
  "portal_ca": "$W/portalca.crt",
  "portal_token_file": "$W/token",
  "portal_signer_cert": "$W/portalca.crt",
  "pod_cert": "$W/pod.crt",
  "pod_key": "$W/pod.key",
  "ca_roots": "$W/ca.crt",
  "listen": ["127.0.0.1:$2"],
  "pull_interval_seconds": 3600,
  "router": {
    "base_config": "$W/base.json5",
    "config": "$d/live.json5",
    "last_good": "$d/last-good.json5",
    "applied_sha_file": "$d/applied.sha",
    "container": "goat-pod-api-probe-no-router"
  }
}
EOF
    # The router configuration is already the rendered one, so the agent restarts no router.
    "$BIN" render --config "$d/config.json" --out "$d/live.json5" >/dev/null 2>&1 || return 1
    openssl dgst -sha256 -r "$d/live.json5" | cut -d' ' -f1 > "$d/applied.sha"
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

startpod() { # <dir>; sets POD_PID
    "$BIN" serve --config "$1/config.json" > "$1/log" 2>&1 &
    POD_PID=$!
    PIDS="$PIDS $POD_PID"
}

stop() { kill "$1" 2>/dev/null; wait "$1" 2>/dev/null; }

# A client-hop run: start a portal stand-in, start a pod that pulls from it once,
# wait for the agent's pull result, stop both. Leaves $W/c-<name>/{log,portal}.
# CLIENT_RESULT: "connected", "refused: <the agent's TLS error>", or "none: <why>".
clientrun() { # <name> <portal kind: go|openssl> <portal args...>
    local name="$1" kind="$2" d="$W/c-$1" port addr ppid
    shift 2
    mkdir -p "$d"
    case "$kind" in
        go)
            "$W/tlsprobe" portal -addr-file "$d/addr" "$@" > "$d/portal" 2>&1 &
            ppid=$!
            waitfor "$d/addr" . 10 || { CLIENT_RESULT="none: stand-in portal did not start"; stop "$ppid"; return; }
            addr="$(cat "$d/addr")"
            ;;
        openssl)
            port="$(freeport)"
            addr="127.0.0.1:$port"
            openssl s_server -accept "$addr" -www "$@" > "$d/portal" 2>&1 < /dev/null &
            ppid=$!
            waitfor "$d/portal" ACCEPT 10 || { CLIENT_RESULT="none: openssl s_server did not start"; stop "$ppid"; return; }
            ;;
    esac
    PIDS="$PIDS $ppid"
    podconf "$d" "$(freeport)" "$addr" || { CLIENT_RESULT="none: goat-pod-api render failed"; stop "$ppid"; return; }
    startpod "$d"
    # The agent's first log line after start-up is the result of its first pull.
    local i=0 line=""
    while [ "$i" -lt 200 ] && [ -z "$line" ]; do
        line="$(grep -vE 'listening on https://|FIPS 140-3:' "$d/log" 2>/dev/null | head -1)"
        [ -n "$line" ] || sleep 0.1
        i=$((i + 1))
    done
    case "$line" in
        "") CLIENT_RESULT="none: the agent logged no pull result within 20 s" ;;
        *tls:*|*x509:*) CLIENT_RESULT="refused: ${line#*: [0-9]*:[0-9]*:[0-9]* }" ;;
        *) CLIENT_RESULT="connected" ;;
    esac
    stop "$POD_PID"
    stop "$ppid"
}

# --- the served pod -----------------------------------------------------------
LP="$(freeport)"
S="$W/served"
mkdir -p "$S"
"$W/tlsprobe" portal -cert "$W/portal.crt" -key "$W/portal.key" -addr-file "$S/portal-addr" > "$S/portal" 2>&1 &
PIDS="$PIDS $!"
waitfor "$S/portal-addr" . 10 || { echo "probe.sh: stand-in portal did not start" >&2; exit 2; }
podconf "$S" "$LP" "$(cat "$S/portal-addr")" || { echo "probe.sh: goat-pod-api render failed" >&2; exit 2; }
startpod "$S"
SERVED_PID=$POD_PID
if ! waitfor "$S/log" 'listening on https://' 15; then
    echo "probe.sh: goat-pod-api did not start; its log:" >&2
    cat "$S/log" >&2
    exit 2
fi

# openssl s_client against the served listener; the HTTP request is on stdin.
sclient() { # <request path|-> <openssl args...>
    local path="$1"
    shift
    if [ "$path" = - ]; then
        openssl s_client -connect "127.0.0.1:$LP" -servername localhost -CAfile "$W/ca.crt" \
            -verify_return_error "$@" < /dev/null 2>&1
    else
        printf 'GET %s HTTP/1.0\r\nHost: localhost\r\n\r\n' "$path" |
            openssl s_client -connect "127.0.0.1:$LP" -servername localhost -CAfile "$W/ca.crt" \
                -verify_return_error -ign_eof "$@" 2>&1
    fi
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
connected() { printf '%s\n' "$1" | grep -qE '^(New|Reused), TLSv1\.[23]|Cipher is [A-Z]'; }

# --- module -------------------------------------------------------------------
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
LINE="$(grep -m1 'FIPS 140-3:' "$S/log")"
if printf '%s\n' "$LINE" | grep -q "GOFIPS140=$MODULE), fips140 enabled=true enforced=true"; then
    pass "module: the serving process runs the module in FIPS mode, enforced (${LINE#*goat-pod-api: })"
else
    fail "module: the serving process runs the module in FIPS mode, enforced (log: ${LINE:-no FIPS line})"
fi
OFF="$W/off"
podconf "$OFF" "$(freeport)" "$(cat "$S/portal-addr")" >/dev/null 2>&1
GODEBUG=fips140=off "$BIN" serve --config "$OFF/config.json" > "$OFF/log" 2>&1 &
OFF_PID=$!
PIDS="$PIDS $OFF_PID"
if waitfor "$OFF/log" 'not in FIPS mode' 10; then
    wait "$OFF_PID" 2>/dev/null
    pass "module: serve refuses to start with GODEBUG=fips140=off ($(grep -m1 'not in FIPS mode' "$OFF/log" | cut -c1-90))"
else
    fail "module: serve refuses to start with GODEBUG=fips140=off (it started)"
fi
stop "$OFF_PID"

# --- approved -------------------------------------------------------------------
OUT="$(sclient /v1/status -tls1_3 -ciphersuites TLS_AES_256_GCM_SHA384 -groups P-256 \
    -cert "$W/user.crt" -key "$W/user.key")"
printf '%s\n' "$OUT" > "$S/approved.out"
if connected "$OUT" && printf '%s\n' "$OUT" | grep -q 'TLS_AES_256_GCM_SHA384' &&
    printf '%s\n' "$OUT" | grep -qE 'prime256v1|P-256|secp256r1' &&
    printf '%s\n' "$OUT" | grep -q 'Verify return code: 0 (ok)' &&
    printf '%s\n' "$OUT" | grep -qE 'HTTP/1\.[01] 200 '; then
    pass "approved: TLS 1.3, TLS_AES_256_GCM_SHA384, P-256, client certificate, server certificate verified (/v1/status HTTP 200)"
else
    fail "approved: TLS 1.3, TLS_AES_256_GCM_SHA384, P-256, client certificate, server certificate verified ($(alertof "$OUT"))"
fi
clientrun approved go -cert "$W/portal.crt" -key "$W/portal.key" -groups P-256
HS="$(grep -m1 '^handshake ' "$W/c-approved/portal")"
if [ "$CLIENT_RESULT" = connected ] && printf '%s\n' "$HS" | grep -qE '^handshake TLS 1\.3 TLS_AES_(128_GCM_SHA256|256_GCM_SHA384) P-256$' &&
    grep -q "^request GET /api/carriage/pods/$SLOT/generation" "$W/c-approved/portal"; then
    pass "approved: client hop: the agent pulls from a portal it verifies against portal_ca (${HS#handshake })"
else
    fail "approved: client hop: the agent pulls from a portal it verifies against portal_ca (${HS:-no handshake}; $CLIENT_RESULT)"
fi

# --- refused --------------------------------------------------------------------
refused() { # <what> <openssl args...>
    local what="$1" out
    shift
    out="$(sclient - "$@" -cert "$W/user.crt" -key "$W/user.key")"
    if connected "$out"; then
        fail "refused: $what (handshake completed)"
    else
        pass "refused: $what ($(alertof "$out"))"
    fi
}
refused "TLS 1.3 offering only TLS_CHACHA20_POLY1305_SHA256" -tls1_3 -ciphersuites TLS_CHACHA20_POLY1305_SHA256
refused "TLS 1.2 offering only ECDHE-ECDSA-CHACHA20-POLY1305" -tls1_2 -cipher ECDHE-ECDSA-CHACHA20-POLY1305
refused "key exchange offering only X25519" -tls1_3 -groups X25519
OUT="$(sclient /v1/status -tls1_3)"
if printf '%s\n' "$OUT" | grep -qE 'HTTP/1\.[01] 401 '; then
    pass "refused: no client certificate: /v1/status refused (HTTP 401)"
else
    fail "refused: no client certificate: /v1/status refused ($(printf '%s\n' "$OUT" | grep -m1 -oE 'HTTP/1\.[01] [0-9]{3}' || alertof "$OUT"))"
fi
na "refused: TLS alert 116 (the listener serves the Gatepost page without a client certificate by design)"

clientrefused() { # <name> <what> <s_server args...>
    local name="$1" what="$2"
    shift 2
    clientrun "$name" openssl -cert "$W/portal.crt" -key "$W/portal.key" "$@"
    case "$CLIENT_RESULT" in
        refused:*)
            local ev
            ev="$(alertof "$(cat "$W/c-$name/portal")")"
            pass "refused: client hop: the agent does not connect to a portal offering $what (portal: ${ev:-no detail}; agent: $(printf '%s' "${CLIENT_RESULT#refused: }" | sed 's/.*: //'))"
            ;;
        connected) fail "refused: client hop: the agent does not connect to a portal offering $what (it connected)" ;;
        *) fail "refused: client hop: the agent does not connect to a portal offering $what ($CLIENT_RESULT)" ;;
    esac
}
clientrefused c13 "only TLS 1.3 TLS_CHACHA20_POLY1305_SHA256" -tls1_3 -ciphersuites TLS_CHACHA20_POLY1305_SHA256
clientrefused c12 "only TLS 1.2 ECDHE-ECDSA-CHACHA20-POLY1305" -tls1_2 -cipher ECDHE-ECDSA-CHACHA20-POLY1305
clientrefused x25519 "only X25519 key exchange" -tls1_3 -groups X25519
clientrun stranger go -cert "$W/stranger.crt" -key "$W/stranger.key"
case "$CLIENT_RESULT" in
    refused:*x509*|refused:*certificate*)
        pass "refused: client hop: the agent does not connect to a portal whose certificate portal_ca does not verify ($(printf '%s' "$CLIENT_RESULT" | sed 's/.*: //'))" ;;
    *) fail "refused: client hop: the agent does not connect to a portal whose certificate portal_ca does not verify ($CLIENT_RESULT)" ;;
esac

# --- group (ADR 1305 decision 5, step 1) --------------------------------------
group() { # <what> <offered groups> <expected group|refused>
    local got
    got="$(fipsclient group -ca "$W/ca.crt" -groups "$2" "127.0.0.1:$LP" 2>&1)"
    if [ "$3" = refused ]; then
        case "$got" in
            error*) pass "group: $1 (${got#error })" ;;
            *) fail "group: $1 (accepted on $got)" ;;
        esac
    elif [ "$got" = "$3" ]; then
        pass "group: $1 (ends on $got)"
    else
        fail "group: $1 (ends on $got)"
    fi
}
group "a FIPS client offering SecP256r1MLKEM768 first ends on it" SecP256r1MLKEM768,P-256 SecP256r1MLKEM768
group "X25519MLKEM768 alone, accepted before, is still accepted" X25519MLKEM768 X25519MLKEM768
group "P-256 alone, accepted before, is still accepted" P-256 P-256
group "SecP384r1MLKEM1024 alone is refused: step 1 adds only SecP256r1MLKEM768" SecP384r1MLKEM1024 refused

HS="$(grep -m1 '^handshake ' "$S/portal")"
if [ "$HS" = "handshake TLS 1.3 TLS_AES_128_GCM_SHA256 X25519MLKEM768" ] || [ "$HS" = "handshake TLS 1.3 TLS_AES_256_GCM_SHA384 X25519MLKEM768" ]; then
    pass "group: agent ends on X25519MLKEM768 against a Go-default portal (step 1: clients unchanged) (${HS#handshake })"
else
    fail "group: agent ends on X25519MLKEM768 against a Go-default portal (step 1: clients unchanged) (${HS:-no handshake})"
fi
OFFERED="$(grep -m1 '^offered ' "$S/portal")"
FIRST="${OFFERED#offered }"
FIRST="${FIRST%%,*}"
if [ -z "$FIRST" ]; then
    fail "group: client hop: agent offers SecP256r1MLKEM768 first (the stand-in portal recorded no offered groups)"
elif [ "$FIRST" = SecP256r1MLKEM768 ]; then
    pass "group: client hop: agent offers SecP256r1MLKEM768 first (${OFFERED})"
else
    na "group: client hop: agent offers SecP256r1MLKEM768 first (designed: ADR 1305 step 2)"
fi
clientrun pq go -cert "$W/portal.crt" -key "$W/portal.key" -groups SecP256r1MLKEM768
HS="$(grep -m1 '^handshake ' "$W/c-pq/portal")"
if [ "$CLIENT_RESULT" = connected ] && printf '%s\n' "$HS" | grep -q ' SecP256r1MLKEM768$'; then
    pass "group: client hop: the agent ends on SecP256r1MLKEM768 with a portal accepting only that group (${HS#handshake })"
else
    fail "group: client hop: the agent ends on SecP256r1MLKEM768 with a portal accepting only that group (${HS:-no handshake}; $CLIENT_RESULT)"
fi

stop "$SERVED_PID"
if [ "$FAILS" -eq 0 ]; then
    echo "goat-pod-api probe: every part passed"
    exit 0
fi
echo "goat-pod-api probe: $FAILS part(s) failed"
exit 1
