#!/usr/bin/env bash
# Probe for the NetBird relay image built on the Go Cryptographic Module (row 8
# of docs/design/validated-encryption-every-hop.md, probe spec in its section 2).
#
# Usage: ops/netbird-relay-fips/tests/probe.sh <netbird-relay-fips image>
#
# It starts the relay as ops/ansible/relay-server.yml does (NB_LISTEN_ADDRESS,
# NB_EXPOSED_ADDRESS rels://, NB_AUTH_SECRET, --tls-cert-file and
# --tls-key-file, here an ECDSA P-256 certificate from a CA the probe makes) and
# proves, against the running container:
#   1. The module. The binary was built with GOFIPS140=v1.0.0-c2097c7c (the
#      snapshot CMVP certificate 5247 covers), and the container's process runs
#      with the image's GODEBUG=fips140 mode. The relay is up on both
#      transports: its log says the QUIC server is listening, as the
#      relay-server.yml check reads it.
#   2. The TCP listener accepts an approved handshake: TLS 1.3 with
#      TLS_AES_256_GCM_SHA384 over ECDHE P-256 connects, and the certificate
#      verifies against the CA.
#   3. The listener refuses what it must: TLS 1.3 offering only
#      TLS_CHACHA20_POLY1305_SHA256, TLS 1.2 offering only
#      ECDHE-ECDSA-CHACHA20-POLY1305, and key exchange offering only X25519.
#      The same image run with GODEBUG=fips140=off accepts both ChaCha20 offers
#      (checked here too), so their refusal is the module enforcing approved
#      mode; it still refuses X25519, which the listener's group list leaves
#      out in either mode.
#   4. The key-exchange groups the listener accepts (ADR 1305 decision 1:
#      SecP256r1MLKEM768, P-256 and P-384, set by listener-tls-groups.patch),
#      on the TCP listener and on the QUIC listener, which clones the same TLS
#      configuration. The client is tests/relaygroup, built by the Dockerfile's
#      probe-client target in the relay's source tree with GOFIPS140 and run in
#      FIPS mode. It reports the group, and whether the relay sent a
#      HelloRetryRequest. A client with Go's default groups ends on
#      SecP256r1MLKEM768; one offering X25519MLKEM768 first and
#      SecP256r1MLKEM768 second ends on SecP256r1MLKEM768 after a
#      HelloRetryRequest; one offering SecP256r1MLKEM768 first ends on it with
#      none; P-256 only ends on P-256; P-384 only on P-384; X25519MLKEM768
#      alone is refused, and so is X25519 alone (that client runs outside FIPS
#      mode, since FIPS mode never offers X25519).
# Peers through the relay on the module, over WebSocket and QUIC with HMAC
# authentication, are upstream's relay tests: the Dockerfile's `test` target,
# under fips140=on, which netbird-relay-fips-image.yml builds before the image.
#
# Needs: docker, openssl. Runs on bash 3.2.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
IMAGE="${1:?usage: probe.sh <netbird-relay-fips image>}"
MODULE="v1.0.0-c2097c7c"
MODE="$(docker image inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$IMAGE" \
    | sed -n 's/^GODEBUG=fips140=//p')"
[ -n "$MODE" ] || { echo "FATAL image $IMAGE sets no GODEBUG=fips140"; exit 1; }

PORT="${RELAY_PROBE_PORT:-33173}"
OFF_PORT=$((PORT + 1))
NAME="relay.zagros.example"
TAG="nb-relay-fips-probe-$$"
WORK="$(mktemp -d)"
FAILS=0

pass() { printf 'PASS  %s\n' "$*"; }
fail() { printf 'FAIL  %s\n' "$*"; FAILS=$((FAILS + 1)); }
die() { printf 'FATAL %s\n' "$*"; exit 1; }

cleanup() {
    rc=$?
    if [ "$rc" -ne 0 ] || [ "$FAILS" -ne 0 ]; then
        for c in relay relay-off; do
            docker inspect "$TAG-$c" >/dev/null 2>&1 || continue
            echo "--- last log lines: $c"
            docker logs --tail 40 "$TAG-$c" 2>&1 || true
        done
    fi
    docker rm -f "$TAG-relay" "$TAG-relay-off" >/dev/null 2>&1 || true
    docker image rm "$TAG-client" >/dev/null 2>&1 || true
    rm -rf "$WORK"
}
trap cleanup EXIT

# --- certificate --------------------------------------------------------------
mkdir -p "$WORK/cfg"
openssl ecparam -name prime256v1 -genkey -noout -out "$WORK/cfg/ca.key" 2>/dev/null
openssl req -x509 -new -key "$WORK/cfg/ca.key" -subj /CN=probe-ca -days 1 -out "$WORK/cfg/ca.pem" 2>/dev/null
openssl ecparam -name prime256v1 -genkey -noout -out "$WORK/cfg/privkey.pem" 2>/dev/null
openssl req -new -key "$WORK/cfg/privkey.pem" -subj "/CN=$NAME" -out "$WORK/srv.csr" 2>/dev/null
printf 'subjectAltName=DNS:%s\n' "$NAME" > "$WORK/ext"
openssl x509 -req -in "$WORK/srv.csr" -CA "$WORK/cfg/ca.pem" -CAkey "$WORK/cfg/ca.key" -CAcreateserial \
    -days 1 -extfile "$WORK/ext" -out "$WORK/srv.pem" 2>/dev/null
cat "$WORK/srv.pem" "$WORK/cfg/ca.pem" > "$WORK/cfg/fullchain.pem"
rm -f "$WORK/cfg/ca.key"
chmod 0755 "$WORK/cfg"
chmod 0644 "$WORK/cfg/"*

start_relay() { # <name> <port> [docker run args...]
    n="$1"; p="$2"; shift 2
    docker run -d --name "$TAG-$n" "$@" \
        -e NB_LOG_LEVEL=info -e "NB_LISTEN_ADDRESS=:$p" -e "NB_EXPOSED_ADDRESS=rels://$NAME:$p" \
        -e "NB_AUTH_SECRET=$(openssl rand -hex 16)" \
        -p "127.0.0.1:$p:$p/tcp" -p "127.0.0.1:$p:$p/udp" \
        -v "$WORK/cfg:/etc/letsencrypt/live/$NAME:ro" \
        "$IMAGE" \
        --tls-cert-file "/etc/letsencrypt/live/$NAME/fullchain.pem" \
        --tls-key-file "/etc/letsencrypt/live/$NAME/privkey.pem" >/dev/null
}
wait_quic() { # <name>
    i=0
    while :; do
        [ "$(docker inspect -f '{{.State.Running}}' "$TAG-$1" 2>/dev/null)" = true ] || return 1
        docker logs "$TAG-$1" 2>&1 | grep -q 'QUIC server listening' && return 0
        i=$((i + 1)); [ "$i" -lt 30 ] || return 1; sleep 1
    done
}
tls() { # <port> <openssl s_client args...>; the negotiated cipher, or nothing
    p="$1"; shift
    out="$(openssl s_client -connect "127.0.0.1:$p" -servername "$NAME" -CAfile "$WORK/cfg/ca.pem" \
        -verify_return_error "$@" </dev/null 2>&1 || true)"
    if printf '%s\n' "$out" | grep -q 'Verify return code: 0 (ok)'; then
        printf '%s\n' "$out" | sed -n 's/.*Cipher is \([A-Z0-9_-]*\).*/\1/p' | grep -v '^0000$' | head -1
    fi
}

start_relay relay "$PORT"
wait_quic relay || die "the relay did not start its QUIC server under GODEBUG=fips140=$MODE"
pass "relay starts under GODEBUG=fips140=$MODE, QUIC server listening"

# --- 1. the module -----------------------------------------------------------
docker cp -q "$TAG-relay:/go/bin/netbird-relay" "$WORK/netbird-relay.bin"
if grep -a -q -F "$(printf '\tGOFIPS140=%s' "$MODULE")" "$WORK/netbird-relay.bin"; then
    pass "netbird-relay binary built with GOFIPS140=$MODULE"
else
    fail "netbird-relay binary does not carry GOFIPS140=$MODULE"
fi
rm -f "$WORK/netbird-relay.bin"
# The image has no shell to read /proc/1/environ; the container's configured
# environment is the one its entrypoint process starts with.
if docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$TAG-relay" | grep -qx "GODEBUG=fips140=$MODE"; then
    pass "relay process runs with GODEBUG=fips140=$MODE"
else
    fail "relay process does not run with GODEBUG=fips140=$MODE"
fi

# --- 2 and 3. the TCP listener -----------------------------------------------
got="$(tls "$PORT" -tls1_3 -ciphersuites TLS_AES_256_GCM_SHA384 -groups P-256)"
[ "$got" = "TLS_AES_256_GCM_SHA384" ] \
    && pass "listener accepts TLS 1.3 AES-256-GCM over P-256, certificate verified" \
    || fail "listener did not complete TLS 1.3 AES-256-GCM over P-256 (got '${got}')"
got="$(tls "$PORT" -tls1_3 -ciphersuites TLS_CHACHA20_POLY1305_SHA256 -groups P-256)"
[ -z "$got" ] && pass "listener refuses TLS 1.3 ChaCha20-Poly1305" \
    || fail "listener accepted TLS 1.3 ChaCha20-Poly1305 ($got)"
got="$(tls "$PORT" -tls1_2 -cipher ECDHE-ECDSA-CHACHA20-POLY1305)"
[ -z "$got" ] && pass "listener refuses TLS 1.2 ChaCha20-Poly1305" \
    || fail "listener accepted TLS 1.2 ChaCha20-Poly1305 ($got)"
got="$(tls "$PORT" -tls1_3 -ciphersuites TLS_AES_256_GCM_SHA384 -groups X25519)"
[ -z "$got" ] && pass "listener refuses X25519-only key exchange" \
    || fail "listener accepted X25519-only key exchange ($got)"

# The control: the same binary outside approved mode accepts both ChaCha20
# offers, and its group list still refuses X25519.
start_relay relay-off "$OFF_PORT" -e GODEBUG=fips140=off
if wait_quic relay-off; then
    a="$(tls "$OFF_PORT" -tls1_3 -ciphersuites TLS_CHACHA20_POLY1305_SHA256 -groups P-256)"
    b="$(tls "$OFF_PORT" -tls1_2 -cipher ECDHE-ECDSA-CHACHA20-POLY1305)"
    if [ -n "$a" ] && [ -n "$b" ]; then
        pass "control: with GODEBUG=fips140=off the same image accepts both ChaCha20 offers"
    else
        fail "control: with GODEBUG=fips140=off the image refused a ChaCha20 offer ('$a' '$b')"
    fi
    c="$(tls "$OFF_PORT" -tls1_3 -ciphersuites TLS_AES_256_GCM_SHA384 -groups X25519)"
    [ -z "$c" ] && pass "control: with GODEBUG=fips140=off the group list still refuses X25519" \
        || fail "control: with GODEBUG=fips140=off the relay accepted X25519-only key exchange ($c)"
else
    fail "control: the relay with GODEBUG=fips140=off did not start"
fi
docker rm -f "$TAG-relay-off" >/dev/null 2>&1 || true

# --- 4. the key-exchange groups, TCP and QUIC ---------------------------------
docker build -q --target probe-client -t "$TAG-client" "$HERE/.." >/dev/null \
    || die "could not build the probe client (Dockerfile target probe-client)"
# Each case: <offer> <expected>. "default" offers Go's default groups;
# "nonfips:" runs the client outside FIPS mode.
CASES="default=SecP256r1MLKEM768/hrr=true
X25519MLKEM768,SecP256r1MLKEM768,CurveP256=SecP256r1MLKEM768/hrr=true
SecP256r1MLKEM768,CurveP256=SecP256r1MLKEM768/hrr=false
CurveP256=CurveP256/hrr=false
CurveP384=CurveP384/hrr=false
X25519MLKEM768=refused
nonfips:X25519=refused"
GROUPS_OUT="$(docker run --rm --network host -v "$WORK/cfg/ca.pem:/ca.pem:ro" \
    -e CASES="$CASES" -e NAME="$NAME" -e PORT="$PORT" "$TAG-client" sh -c '
        for t in tcp quic; do
            for c in $CASES; do
                offer="${c%%=*}"; mode=only; flags=""
                case "$offer" in nonfips:*) mode=off; flags="-nonfips"; offer="${offer#nonfips:}" ;; esac
                [ "$offer" = default ] || flags="$flags -groups $offer"
                [ "$t" = quic ] && flags="$flags -quic"
                printf "%s %s " "$t" "${c%%=*}"
                GODEBUG=fips140=$mode relaygroup -ca /ca.pem -name "$NAME" $flags "127.0.0.1:$PORT" 2>>/tmp/client-stderr || true
            done
        done
        # The client'"'"'s stderr (quic-go warns on a small UDP receive buffer) goes
        # after the result lines, never onto one.
        if [ -s /tmp/client-stderr ]; then echo "--- client stderr"; cat /tmp/client-stderr; fi' 2>&1)" || true
printf '%s\n' "$CASES" | while IFS= read -r c; do
    offer="${c%%=*}"; want="${c#*=}"
    for t in tcp quic; do
        line="$(printf '%s\n' "$GROUPS_OUT" | awk -v t="$t" -v o="$offer" '$1 == t && $2 == o { print; exit }')"
        set -- $line
        if [ "$want" = refused ]; then
            got="${3:-none}"
        else
            got="${3:-none}/${5:-}"
        fi
        if [ "$got" = "$want" ]; then
            printf 'PASS  %s %s: %s\n' "$t" "$offer" "$want"
        else
            printf 'FAIL  %s %s: want %s, got %s\n' "$t" "$offer" "$want" "${line:-no output}"
        fi
    done
done > "$WORK/groups"
cat "$WORK/groups"
FAILS=$((FAILS + $(grep -c '^FAIL' "$WORK/groups" || true)))
if grep -q '^FAIL' "$WORK/groups"; then
    echo "--- probe client output"
    printf '%s\n' "$GROUPS_OUT" | tail -30
fi

if docker logs "$TAG-relay" 2>&1 | grep -E -i 'panic|fips140|not allowed in FIPS' >"$WORK/fipslog"; then
    fail "relay log names a FIPS refusal or a panic: $(head -3 "$WORK/fipslog" | tr '\n' ' ')"
else
    pass "relay log has no FIPS refusal and no panic"
fi

if [ "$FAILS" -ne 0 ]; then
    echo "netbird-relay fips probe: $FAILS check(s) failed"
    exit 1
fi
echo "netbird-relay fips probe: all checks passed"
