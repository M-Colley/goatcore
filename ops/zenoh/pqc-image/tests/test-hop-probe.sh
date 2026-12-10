#!/usr/bin/env bash
# test-hop-probe.sh: hop-probe.sh runs every part even when a refusal carries
# no alert text.
#
# A local openssl s_server stands in for the router. Its certificate names
# goat-zenoh-router only, so a probe of 127.0.0.1 without --name fails
# verification on every handshake: each is refused with no alert in
# s_client's output. The probe must still print part 3 and part 4 and its
# closing count, and exit 1, not stop at the first refusal.
#
# Needs openssl 3 and bash 3.2. Runs in seconds.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
PROBE="$HERE/hop-probe.sh"
WORK="$(mktemp -d)"
SERVER_PID=""
cleanup() {
    [ -z "$SERVER_PID" ] || kill "$SERVER_PID" 2>/dev/null || true
    rm -rf "$WORK"
}
trap cleanup EXIT

FAILS=0
check() {
    if grep -qF -- "$2" "$WORK/out"; then
        printf 'PASS  %s\n' "$1"
    else
        printf 'FAIL  %s: no line "%s"\n' "$1" "$2"
        FAILS=$((FAILS + 1))
    fi
}

cd "$WORK"
openssl ecparam -name prime256v1 -genkey -noout -out ca.key 2>/dev/null
openssl req -x509 -new -key ca.key -subj /CN=test-ca -days 1 -out ca.pem 2>/dev/null
for who in srv cli; do
    openssl ecparam -name prime256v1 -genkey -noout -out "$who.key" 2>/dev/null
done
printf 'subjectAltName=DNS:goat-zenoh-router\n' >srv.ext
printf 'extendedKeyUsage=clientAuth\n' >cli.ext
openssl req -new -key srv.key -subj /CN=goat-zenoh-router -out srv.csr 2>/dev/null
openssl req -new -key cli.key -subj /CN=test-client -out cli.csr 2>/dev/null
for who in srv cli; do
    openssl x509 -req -in "$who.csr" -CA ca.pem -CAkey ca.key -CAcreateserial \
        -days 1 -extfile "$who.ext" -out "$who.pem" 2>/dev/null
done
printf 'goat FIPS: AWS-LC FIPS module active\n' >router.log

# A free port: the server binds 0 and reports the port it got.
openssl s_server -accept 127.0.0.1:0 -naccept 64 -tls1_3 -cert srv.pem -key srv.key \
    -CAfile ca.pem -Verify 1 -www >server.out 2>&1 </dev/null &
SERVER_PID=$!
PORT=""
for _ in $(seq 1 50); do
    PORT=$(sed -n 's/^ACCEPT .*:\([0-9][0-9]*\)$/\1/p' server.out | head -1)
    [ -n "$PORT" ] && break
    sleep 0.1
done
[ -n "$PORT" ] || { echo "FATAL s_server did not start"; cat server.out; exit 2; }

rc=0
HOLD_S=1 bash "$PROBE" --endpoint "127.0.0.1:$PORT" --ca ca.pem --cert cli.pem \
    --key cli.key --log router.log >out 2>&1 || rc=$?
cat out

check "part 3 ran: the TLS 1.3 ChaCha20 refusal is reported" "refused: TLS 1.3 offering only TLS_CHACHA20_POLY1305_SHA256 (connection closed)"
check "part 3 ran to its end: the no-certificate refusal is reported" "refused: an approved handshake with no client certificate"
check "part 4 ran: the negotiated group is reported" "group: offered SecP256r1MLKEM768 first"
check "the probe reached its closing count" "part(s) failed"
if [ "$rc" -eq 1 ]; then
    printf 'PASS  the probe exits 1\n'
else
    printf 'FAIL  the probe exits %s, must be 1\n' "$rc"
    FAILS=$((FAILS + 1))
fi

[ "$FAILS" -eq 0 ] || { echo "test-hop-probe: $FAILS check(s) failed"; exit 1; }
echo "test-hop-probe: every check passed"
