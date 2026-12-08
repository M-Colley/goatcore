#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Boundary host FIPS probe (docs/design/validated-encryption-every-hop.md, row 2, section 2).
#
# Proves at runtime, on a host with an OpenSSL FIPS provider installed (fips.so in OpenSSL's
# modules directory, its fipsmodule.cnf at FIPS_MODULE_CNF):
#   1. the boundary monitor runs on the FIPS provider: it prints its FIPS marker, fips.so is
#      mapped into its process, and without the FIPS configuration it refuses to start;
#   2. its TLS hop accepts TLS 1.3 with TLS_AES_256_GCM_SHA384 on P-256 and a client
#      certificate from the CA, and the role's health check passes;
#   3. it refuses a client offering only TLS_CHACHA20_POLY1305_SHA256 and a client with no
#      certificate; a client offering X25519 then P-256 gets P-256, and one offering only X25519
#      is refused (the role's OpenSSL configuration limits TLS to the NIST curves);
#   4. strongSwan's charon, with the role's goat-fips.strongswan.conf and OpenSSL configuration,
#      has fips.so mapped and takes every algorithm it registers (ciphers, hashers, PRFs, XOFs,
#      DRBGs, the RNG) from the openssl plugin, the nonce generator aside; without the FIPS
#      configuration charon refuses to start (exit 66).
# Part 4 needs root and charon-systemd; SKIP_CHARON=1 leaves it out (reported, never a pass).
# Prints one line per check, PASS or FAIL, and exits non-zero on any FAIL.
#
# probe.sh --host ... reads a boundary host the role has applied instead, starting nothing (host.sh).
set -u

if [ "${1:-}" = --host ]; then
    exec bash "$(cd "$(dirname "$0")" && pwd)/host.sh" "$@"
fi

here=$(cd "$(dirname "$0")" && pwd)
sbn=$(cd "$here/.." && pwd)
role=$(cd "$sbn/../ansible/roles/simple-bn" && pwd)
FIPS_MODULE_CNF=${FIPS_MODULE_CNF:-/usr/lib/ssl/fipsmodule.cnf}
PORT=${PORT:-18740}

work=$(mktemp -d)
pids=""
cleanup() {
    for p in $pids; do kill "$p" 2>/dev/null; done
    rm -rf "$work"
}
trap cleanup EXIT

fails=0
pass() { echo "PASS $1"; }
fail() { echo "FAIL $1"; fails=$((fails + 1)); }
check() { # name, then a command that must succeed
    local name=$1
    shift
    if "$@" >"$work/last.out" 2>&1; then pass "$name"; else fail "$name"; sed 's/^/    /' "$work/last.out" | head -5; fi
}

# The role's OpenSSL configuration, rendered with this host's module configuration.
sed -e "s#{{ simple_bn_fips_module_cnf }}#$FIPS_MODULE_CNF#" \
    -e 's#{{ simple_bn_fips_cmvp_certificate }}#(probe)#' \
    -e "s#{{ ansible_managed | default('Managed by the simple-bn role') }}#rendered by fips-probe#" \
    "$role/templates/openssl-fips.cnf.j2" >"$work/openssl-fips.cnf"
if grep -q '{{' "$work/openssl-fips.cnf"; then fail "render openssl-fips.cnf.j2"; fi
FIPS_CNF="$work/openssl-fips.cnf"

check "the FIPS provider is active under the role's configuration" \
    sh -c "OPENSSL_CONF='$FIPS_CNF' openssl list -providers | grep -A2 'name: OpenSSL FIPS Provider' | grep -q 'status: active'"

# Credentials: a CA, the monitor's certificate (P-256, IP 127.0.0.1) and a client certificate.
cred="$work/cred"
mkdir -p "$cred"
(
    cd "$work" || exit 1
    openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 1 -subj /CN=probe-ca \
        -keyout ca.key -out "$cred/monitor-ca.crt"
    openssl req -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -subj /CN=monitor -keyout "$cred/monitor.key" -out m.csr
    printf 'subjectAltName=IP:127.0.0.1\nextendedKeyUsage=serverAuth\n' >m.ext
    openssl x509 -req -in m.csr -CA "$cred/monitor-ca.crt" -CAkey ca.key -CAcreateserial -days 1 -extfile m.ext -out "$cred/monitor.crt"
    openssl req -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -subj /CN=checker -keyout client.key -out c.csr
    printf 'extendedKeyUsage=clientAuth\n' >c.ext
    openssl x509 -req -in c.csr -CA "$cred/monitor-ca.crt" -CAkey ca.key -CAcreateserial -days 1 -extfile c.ext -out client.crt
) >"$work/certs.log" 2>&1 || { fail "make test certificates"; cat "$work/certs.log"; exit 1; }
mkdir -p "$work/status"

# 1. Negative control: without the FIPS configuration, --require-fips refuses to start.
if env -u OPENSSL_CONF CREDENTIALS_DIRECTORY="$cred" timeout 5 python3 "$sbn/bn_monitor.py" --bind 127.0.0.1 \
    --port "$PORT" --status-dir "$work/status" --tls-credentials --require-fips >"$work/neg.log" 2>&1; then
    fail "negative control: the monitor refuses to start without the FIPS provider"
elif grep -q 'not starting' "$work/neg.log"; then
    pass "negative control: the monitor refuses to start without the FIPS provider"
else
    fail "negative control: the monitor refuses to start without the FIPS provider"; head -5 "$work/neg.log"
fi

# 1. The monitor on the FIPS provider.
OPENSSL_CONF="$FIPS_CNF" CREDENTIALS_DIRECTORY="$cred" python3 "$sbn/bn_monitor.py" --bind 127.0.0.1 --port "$PORT" \
    --status-dir "$work/status" --tls-credentials --require-fips >"$work/monitor.log" 2>&1 &
mon=$!
pids="$pids $mon"
i=0
while [ $i -lt 50 ] && ! grep -q 'goat FIPS: OpenSSL FIPS provider active' "$work/monitor.log"; do sleep 0.1; i=$((i + 1)); done
check "the monitor prints its FIPS marker" grep -q 'goat FIPS: OpenSSL FIPS provider active' "$work/monitor.log"
check "fips.so is mapped into the monitor's process" grep -q '/fips\.so$' "/proc/$mon/maps"
sleep 0.5

# 2. Approved handshake: TLS 1.3, AES-256-GCM, P-256, client certificate. The client is OpenSSL's own
# command line on its default provider, so the server's refusal or acceptance is the server's alone.
approved() {
    echo | env -u OPENSSL_CONF openssl s_client -connect "127.0.0.1:$PORT" -tls1_3 -ciphersuites TLS_AES_256_GCM_SHA384 \
        -groups P-256 -CAfile "$cred/monitor-ca.crt" -cert "$work/client.crt" -key "$work/client.key" -verify_return_error \
        -brief 2>&1 | tee "$work/approved.log" | grep -q 'Ciphersuite: TLS_AES_256_GCM_SHA384'
}
check "approved handshake: TLS 1.3, TLS_AES_256_GCM_SHA384, P-256, client certificate" approved
check "the role's health check passes with a client certificate" \
    sh -c "env -u OPENSSL_CONF python3 '$sbn/bn_monitor_check.py' 127.0.0.1 $PORT '$cred/monitor-ca.crt' '$work/client.crt' '$work/client.key' | grep -qx ok"

# 3. Refusals.
chacha() {
    ! echo | env -u OPENSSL_CONF openssl s_client -connect "127.0.0.1:$PORT" -tls1_3 \
        -ciphersuites TLS_CHACHA20_POLY1305_SHA256 -cert "$work/client.crt" -key "$work/client.key" -brief 2>&1 \
        | grep -q 'Ciphersuite: TLS_CHACHA20_POLY1305_SHA256'
}
check "refuses a client offering only TLS_CHACHA20_POLY1305_SHA256" chacha
# The group: a client offering X25519 first, as a default client does, gets P-256 (the configuration
# limits TLS to the NIST curves; the FIPS provider also supplies X25519), and one offering only X25519
# is refused.
x25519_first() {
    echo | env -u OPENSSL_CONF openssl s_client -connect "127.0.0.1:$PORT" -tls1_3 -ciphersuites TLS_AES_256_GCM_SHA384 \
        -groups X25519:P-256 -CAfile "$cred/monitor-ca.crt" -cert "$work/client.crt" -key "$work/client.key" -verify_return_error \
        -brief 2>&1 | tee "$work/group.log" | grep -q -E 'Temp Key: ECDH, prime256v1|Negotiated TLS1.3 group: (prime256v1|P-256|secp256r1)'
}
check "a client offering X25519 then P-256 gets P-256" x25519_first
x25519_only() {
    ! echo | env -u OPENSSL_CONF openssl s_client -connect "127.0.0.1:$PORT" -tls1_3 -groups X25519 \
        -cert "$work/client.crt" -key "$work/client.key" -brief 2>&1 | grep -q 'CONNECTION ESTABLISHED'
}
check "refuses a client offering only X25519" x25519_only
check "refuses a client with no certificate (the role's health check without one)" \
    sh -c "env -u OPENSSL_CONF python3 '$sbn/bn_monitor_check.py' 127.0.0.1 $PORT '$cred/monitor-ca.crt' | grep -qx 'ok: refused without a client certificate'"

# 4. charon.
if [ "${SKIP_CHARON:-0}" = 1 ]; then
    echo "SKIP charon (SKIP_CHARON=1)"
elif [ "$(id -u)" != 0 ] || ! command -v charon-systemd >/dev/null 2>&1; then
    fail "charon checks need root and charon-systemd (set SKIP_CHARON=1 to leave them out)"
else
    install -m 0644 "$role/files/goat-fips.strongswan.conf" /etc/strongswan.d/goat-fips.conf
    run_charon() { # OPENSSL_CONF value ('' for none); leaves charon running, pid in $cpid
        pkill -x charon-systemd 2>/dev/null
        sleep 1
        if [ -n "$1" ]; then
            OPENSSL_CONF="$1" charon-systemd >"$work/charon.log" 2>&1 &
        else
            env -u OPENSSL_CONF charon-systemd >"$work/charon.log" 2>&1 &
        fi
        cpid=$!
        pids="$pids $cpid"
        i=0
        while [ $i -lt 50 ] && ! swanctl --stats >/dev/null 2>&1; do
            kill -0 "$cpid" 2>/dev/null || break
            sleep 0.2
            i=$((i + 1))
        done
        swanctl --list-algs >"$work/algs.txt" 2>&1
    }
    run_charon "$FIPS_CNF"
    check "fips.so is mapped into charon" grep -q '/fips\.so$' "/proc/$cpid/maps"
    check "charon takes AES_GCM_16 from the openssl plugin" grep -q 'AES_GCM_16\[openssl\]' "$work/algs.txt"
    check "charon has neither the aesni nor the aes plugin loaded" sh -c "! grep -q -E '\[(aesni|aes)\]' '$work/algs.txt'"
    check "charon takes HASH_SHA2_256 and RNG_STRONG from the openssl plugin" \
        sh -c "grep -q 'HASH_SHA2_256\[openssl\]' '$work/algs.txt' && grep -q 'RNG_STRONG\[openssl\]' '$work/algs.txt'"
    # Every registered algorithm comes from openssl; the one exception is the nonce generator,
    # which is not a cryptographic algorithm and draws its bytes from the RNG above.
    check "every algorithm charon registers, but the nonce generator, comes from the openssl plugin" \
        sh -c "grep -E '^  [A-Z0-9_]+\[' '$work/algs.txt' | grep -v -e '\[openssl\]' -e '^  NONCE_GEN\[nonce\]\$' | sed 's/^/    not openssl: /' | grep . && exit 1; grep -q '\[openssl\]' '$work/algs.txt'"
    run_charon ""
    # Negative control: with the role's strongSwan configuration (the openssl plugin in FIPS mode, the
    # plugins that would supply algorithms outside it not loaded) and no FIPS configuration, charon
    # refuses to start: it exits with 66, strongSwan's "initialization failed". A charon that runs
    # here fails the check, whatever it registers.
    nofips_refused() {
        if kill -0 "$cpid" 2>/dev/null; then
            echo "charon runs without the FIPS configuration"
            swanctl --list-algs 2>&1 | grep '\[openssl\]' | head -3
            return 1
        fi
        wait "$cpid"
        st=$?
        [ "$st" = 66 ] || { echo "charon exited with $st, not 66 (initialization failed)"; return 1; }
    }
    check "negative control: without the FIPS configuration charon refuses to start (exit 66, initialization failed)" nofips_refused
    pkill -x charon-systemd 2>/dev/null
    rm -f /etc/strongswan.d/goat-fips.conf
fi

if [ "$fails" -ne 0 ]; then
    echo "fips-probe: $fails check(s) failed"
    exit 1
fi
echo "fips-probe: all checks passed"
