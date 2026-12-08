#!/usr/bin/env bash
# hop-probe.sh: the probe of docs/design/validated-encryption-every-hop.md §2
# for the data router, run against a router that is already serving.
#
#   hop-probe.sh --endpoint HOST:PORT --ca FILE --cert FILE --key FILE
#                [--name SERVER_NAME] [--log FILE | --container NAME]
#                [--group NAME]
#
# --endpoint  the router's TLS listener (a goatnet's is tls/<address>:7447)
# --ca        the root the router's certificate chains to, and that it
#             verifies client certificates against (root_ca_certificate)
# --cert/--key a client certificate the router accepts
# --name      the name to verify the router's certificate against (default:
#             HOST of --endpoint)
# --log       the router's log since its start, or
# --container the router's container on this host, whose log is read
# --group     the group the hop must negotiate (default SecP256r1MLKEM768,
#             ADR 1305 decision 1)
#
# Parts, each printed PASS or FAIL:
#   1. The module. The router's log carries the marker the FIPS image prints
#      once AWS-LC's FIPS module is active: "goat FIPS: AWS-LC FIPS module
#      active". Skipped (printed SKIP, and the probe fails) without --log or
#      --container.
#   2. The hop accepts an approved handshake: TLS 1.3, TLS_AES_256_GCM_SHA384,
#      ECDHE on P-256, the client certificate, and the router's certificate
#      verifying against --ca for --name.
#   3. The hop refuses what it must: TLS 1.3 offering only
#      TLS_CHACHA20_POLY1305_SHA256; TLS 1.2 offering only
#      ECDHE-ECDSA-CHACHA20-POLY1305 and ECDHE-RSA-CHACHA20-POLY1305; key
#      exchange offering only X25519; and no client certificate. Each line
#      names the alert the router sent. Both router images serve TLS 1.3
#      only, so they refuse the TLS 1.2 offer by version (alert 70); the
#      image without FIPS accepts the ChaCha20 and X25519 offers, which is
#      what the FIPS module refuses (alert 40).
#   4. The negotiated group (ADR 1305). A client offering SecP256r1MLKEM768
#      first, then X25519MLKEM768 and P-256, with the client certificate,
#      ends on --group. And while the router still accepts every FIPS group
#      (ADR 1305 steps 1 and 2), a client offering only X25519MLKEM768 with
#      the client certificate is accepted, so clients not yet moved keep
#      connecting. Needs openssl 3.5 or later for the hybrid names.
#
# A refused handshake is one that ends without the router accepting the
# session: an alert, a closed connection, or no negotiated cipher. Under
# TLS 1.3 a server that wants a client certificate sends its refusal after
# the client's Finished, so each attempt keeps the connection open for
# HOLD_S seconds (default 3) and reads what the router sends.
#
# Exits 0 only when every part passes. Needs openssl 3 and bash 3.2.
set -euo pipefail

ENDPOINT="" CA="" CERT="" KEY="" NAME="" LOG="" CONTAINER=""
GROUP="SecP256r1MLKEM768"
HOLD_S="${HOLD_S:-3}"
MARKER="goat FIPS: AWS-LC FIPS module active"

usage() { sed -n '4,7p' "$0" >&2; exit 2; }
while [ $# -gt 0 ]; do
    case "$1" in
        --endpoint) ENDPOINT="$2"; shift 2 ;;
        --ca) CA="$2"; shift 2 ;;
        --cert) CERT="$2"; shift 2 ;;
        --key) KEY="$2"; shift 2 ;;
        --name) NAME="$2"; shift 2 ;;
        --log) LOG="$2"; shift 2 ;;
        --container) CONTAINER="$2"; shift 2 ;;
        --group) GROUP="$2"; shift 2 ;;
        *) usage ;;
    esac
done
[ -n "$ENDPOINT" ] && [ -n "$CA" ] && [ -n "$CERT" ] && [ -n "$KEY" ] || usage
for f in "$CA" "$CERT" "$KEY"; do
    [ -r "$f" ] || { echo "FATAL cannot read $f"; exit 2; }
done
[ -n "$NAME" ] || NAME="${ENDPOINT%:*}"

FAILS=0
pass() { printf 'PASS  %s\n' "$*"; }
fail() { printf 'FAIL  %s\n' "$*"; FAILS=$((FAILS + 1)); }

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

# attempt LABEL [s_client options...]: one handshake held open HOLD_S
# seconds; its output in $WORK/LABEL. Prints "accepted" when a cipher was
# negotiated and the router sent no alert and did not close before the hold
# ended, otherwise "refused".
attempt() {
    label="$1"; shift
    out="$WORK/$label"
    (sleep "$HOLD_S") | openssl s_client -connect "$ENDPOINT" -servername "$NAME" \
        -CAfile "$CA" -verify_return_error -verify_hostname "$NAME" \
        "$@" >"$out" 2>&1 || true
    if grep -Eq '^ *(New|Reused), TLSv1\.[23], Cipher is [A-Z0-9_-]+' "$out" \
        && ! grep -Eqi 'alert|errno|closed|error:' "$out"; then
        echo accepted
    else
        echo refused
    fi
}

echo "hop-probe: $ENDPOINT (name $NAME)"

# 1. The module.
if [ -n "$CONTAINER" ]; then
    docker logs "$CONTAINER" >"$WORK/router.log" 2>&1 || { fail "module: cannot read the log of container $CONTAINER"; }
    LOG="$WORK/router.log"
fi
if [ -n "$LOG" ]; then
    if grep -qF "$MARKER" "$LOG"; then
        pass "module: the router's log carries \"$MARKER\""
    else
        fail "module: the router's log has no \"$MARKER\""
    fi
else
    printf 'SKIP  module: no --log or --container given\n'
    FAILS=$((FAILS + 1))
fi

# 2. An approved handshake.
r=$(attempt approved -tls1_3 -ciphersuites TLS_AES_256_GCM_SHA384 -groups P-256 -cert "$CERT" -key "$KEY")
if [ "$r" = accepted ] && grep -q 'Verify return code: 0 (ok)' "$WORK/approved" \
    && grep -q 'TLS_AES_256_GCM_SHA384' "$WORK/approved"; then
    pass "approved: TLS 1.3, TLS_AES_256_GCM_SHA384, P-256, client certificate, router certificate verified"
else
    fail "approved: TLS 1.3, TLS_AES_256_GCM_SHA384, P-256 with a client certificate was not accepted"
    sed -n '1,40p' "$WORK/approved"
fi

# 3. Refusals.
refuse() {
    label="$1"; what="$2"; shift 2
    r=$(attempt "$label" "$@")
    if [ "$r" = refused ]; then
        why=$(grep -Eo 'alert [a-z0-9 ]+|SSL alert number [0-9]+|errno=[0-9]+' "$WORK/$label" | head -2 | tr '\n' ' ')
        pass "refused: $what (${why:-connection closed})"
    else
        fail "accepted, must be refused: $what"
        sed -n '1,30p' "$WORK/$label"
    fi
}
refuse chacha13 "TLS 1.3 offering only TLS_CHACHA20_POLY1305_SHA256" \
    -tls1_3 -ciphersuites TLS_CHACHA20_POLY1305_SHA256 -cert "$CERT" -key "$KEY"
refuse chacha12 "TLS 1.2 offering only ECDHE-ECDSA-CHACHA20-POLY1305 and ECDHE-RSA-CHACHA20-POLY1305" \
    -tls1_2 -cipher ECDHE-ECDSA-CHACHA20-POLY1305:ECDHE-RSA-CHACHA20-POLY1305 -cert "$CERT" -key "$KEY"
refuse x25519 "key exchange offering only X25519" \
    -tls1_3 -groups X25519 -cert "$CERT" -key "$KEY"
refuse nocert "an approved handshake with no client certificate" \
    -tls1_3 -ciphersuites TLS_AES_256_GCM_SHA384 -groups P-256

# 4. The negotiated group.
r=$(attempt group -tls1_3 -groups SecP256r1MLKEM768:X25519MLKEM768:P-256 -cert "$CERT" -key "$KEY")
got=$(sed -n 's/^Negotiated TLS1\.3 group: *//p' "$WORK/group" | head -1)
if [ "$r" = accepted ] && [ "$got" = "$GROUP" ]; then
    pass "group: offered SecP256r1MLKEM768 first, negotiated $got"
else
    fail "group: offered SecP256r1MLKEM768 first, negotiated ${got:-none}, must be $GROUP"
fi
r=$(attempt xonly -tls1_3 -groups X25519MLKEM768 -cert "$CERT" -key "$KEY")
got=$(sed -n 's/^Negotiated TLS1\.3 group: *//p' "$WORK/xonly" | head -1)
if [ "$r" = accepted ] && [ "$got" = X25519MLKEM768 ]; then
    pass "group: a client offering only X25519MLKEM768 is accepted (ADR 1305 steps 1 and 2)"
else
    fail "group: a client offering only X25519MLKEM768 was not accepted (ADR 1305 steps 1 and 2)"
fi

if [ "$FAILS" -eq 0 ]; then
    echo "hop-probe: every part passed"
    exit 0
fi
echo "hop-probe: $FAILS part(s) failed"
exit 1
