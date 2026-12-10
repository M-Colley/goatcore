#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Boundary host FIPS probe, host mode (docs/design/validated-encryption-every-hop.md, row 2, section 2):
# run as root on a boundary host the simple-bn role has applied with simple_bn_fips and
# simple_bn_monitor_tls. It reads the running host and never starts, stops or reconfigures anything.
#
#   probe.sh --host --client-cert FILE --client-key FILE [--ca FILE] [--openssl-conf FILE]
#
#   --client-cert/--client-key  a client certificate the monitors' client CA issued
#   --ca                        the monitors' client CA, which also issued their certificates
#                               (default /etc/simple-bn/tls/monitor-ca.crt)
#   --openssl-conf              the role's OpenSSL configuration (default /etc/simple-bn/openssl-fips.cnf)
#
# Parts, in order: module (the FIPS provider active under the role's configuration with the default
# provider not loaded, its CMVP certificate recorded, and fips.so mapped into each running monitor and
# into charon, every algorithm charon registers from the openssl plugin), approved, refused and group,
# for every monitor listening. One line per check: PASS, FAIL or SKIP (a SKIP counts as a failure).
# Exit 0 when every part passed, 1 when a part failed, 2 on bad arguments.
set -u

CA=/etc/simple-bn/tls/monitor-ca.crt
CNF=/etc/simple-bn/openssl-fips.cnf
CERT=""
KEY=""
while [ $# -gt 0 ]; do
    case "$1" in
    --host) shift ;;
    --client-cert) CERT=${2:-}; shift 2 ;;
    --client-key) KEY=${2:-}; shift 2 ;;
    --ca) CA=${2:-}; shift 2 ;;
    --openssl-conf) CNF=${2:-}; shift 2 ;;
    *) echo "host.sh: unknown argument $1" >&2; exit 2 ;;
    esac
done
[ -n "$CERT" ] && [ -n "$KEY" ] || { echo "host.sh: --client-cert and --client-key are needed" >&2; exit 2; }
for f in "$CERT" "$KEY" "$CA" "$CNF"; do [ -r "$f" ] || { echo "host.sh: cannot read $f" >&2; exit 2; }; done
[ "$(id -u)" = 0 ] || { echo "host.sh: run as root (it reads the services' process maps)" >&2; exit 2; }

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
failed_parts=""
pass() { echo "PASS  $1: $2"; }
fail() { echo "FAIL  $1: $2"; case " $failed_parts " in *" $1 "*) ;; *) failed_parts="$failed_parts $1" ;; esac; }
skip() { echo "SKIP  $1: $2"; case " $failed_parts " in *" $1 "*) ;; *) failed_parts="$failed_parts $1" ;; esac; }
# s_client against an endpoint with the client's own default provider, so what is refused or accepted
# is the server's choice alone. Output in $work/out.
tls() { # endpoint, then s_client options
    local ep=$1
    shift
    # -brief: the protocol, ciphersuite, verification and group, and the server's reply after them
    # (without it s_client's session dump comes instead of the reply). -ign_eof: wait for the reply
    # after the request is sent. Judged by the output only: s_client exits 1 after a full answer,
    # since the monitor's HTTP/1.0 server closes without a TLS close_notify.
    printf 'GET /healthz HTTP/1.0\r\n\r\n' | timeout 10 env -u OPENSSL_CONF openssl s_client -brief -connect "$ep" \
        -CAfile "$CA" -verify_return_error -ign_eof "$@" >"$work/out" 2>&1 || true
}
alert() { # the alert the server sent, with its number (e.g. "alert handshake failure, 40")
    local a n
    a=$(grep -o -E 'alert [a-z ]+[a-z]' "$work/out" | head -1)
    n=$(grep -o -E 'SSL alert number [0-9]+' "$work/out" | head -1 | grep -o -E '[0-9]+$')
    if [ -n "$a" ]; then printf '%s%s\n' "$a" "${n:+, $n}"
    elif [ -n "$n" ]; then printf 'alert %s\n' "$n"
    else grep -o -E 'no protocols available|no ciphers available' "$work/out" | head -1; fi
}

# module
if OPENSSL_CONF="$CNF" openssl list -providers >"$work/prov" 2>&1 \
    && grep -A2 'name: OpenSSL FIPS Provider' "$work/prov" | grep -q 'status: active'; then
    v=$(grep -A1 'name: OpenSSL FIPS Provider' "$work/prov" | sed -n 's/.*version: //p' | head -1)
    pass module "the FIPS provider is active under $CNF (OpenSSL FIPS Provider $v)"
else
    fail module "the FIPS provider is active under $CNF"
fi
if grep -q -E '^[[:space:]]+default$' "$work/prov"; then fail module "the default provider is not loaded"; else pass module "the default provider is not loaded"; fi
cmvp=$(sed -n 's/.*CMVP certificate \([0-9][0-9]*\).*/\1/p' "$CNF" | head -1)
if [ -n "$cmvp" ]; then pass module "CMVP certificate recorded ($cmvp, in $CNF)"; else fail module "CMVP certificate recorded in $CNF"; fi

endpoints=""
for unit in bn-monitor bn-monitor-receiver; do
    systemctl is-active -q "$unit" || continue
    pid=$(systemctl show -p MainPID --value "$unit")
    if grep -q '/fips\.so$' "/proc/$pid/maps" 2>/dev/null; then
        pass module "fips.so is mapped into $unit (pid $pid)"
    else
        fail module "fips.so is mapped into $unit (pid $pid)"
    fi
    if journalctl -u "$unit" -b -o cat 2>/dev/null | grep -q 'goat FIPS: OpenSSL FIPS provider active'; then
        pass module "$unit printed its FIPS marker"
    else
        fail module "$unit printed its FIPS marker"
    fi
    ep=$(ss -Htlnp 2>/dev/null | grep "pid=$pid," | awk '{print $4}' | head -1)
    if [ -n "$ep" ]; then endpoints="$endpoints $unit=$ep"; else fail module "$unit listens on a TCP port"; fi
done
[ -n "$endpoints" ] || fail module "a monitor is running (bn-monitor, bn-monitor-receiver)"

if systemctl is-active -q strongswan; then
    cpid=$(systemctl show -p MainPID --value strongswan)
    if grep -q '/fips\.so$' "/proc/$cpid/maps" 2>/dev/null; then
        pass module "fips.so is mapped into charon (pid $cpid)"
    else
        fail module "fips.so is mapped into charon (pid $cpid)"
    fi
    swanctl --list-algs >"$work/algs" 2>&1
    other=$(grep -E '^  [A-Z0-9_]+\[' "$work/algs" | grep -v -e '\[openssl\]' -e '^  NONCE_GEN\[nonce\]$' | tr -d ' ' | tr '\n' ' ')
    if [ -z "$other" ] && grep -q '\[openssl\]' "$work/algs"; then
        pass module "every algorithm charon registers, but the nonce generator, comes from the openssl plugin ($(grep -c '\[openssl\]' "$work/algs") algorithms)"
    else
        fail module "every algorithm charon registers comes from the openssl plugin (not openssl: ${other:-none registered})"
    fi
else
    skip module "charon: the strongswan service is not running"
fi

for e in $endpoints; do
    unit=${e%%=*}
    ep=${e#*=}
    # approved
    ok=no
    tls "$ep" -tls1_3 -ciphersuites TLS_AES_256_GCM_SHA384 -groups P-256 -cert "$CERT" -key "$KEY"
    if grep -q 'Ciphersuite: TLS_AES_256_GCM_SHA384\|Cipher is TLS_AES_256_GCM_SHA384' "$work/out" \
        && grep -q -E '^Verification: OK|Verify return code: 0 \(ok\)' "$work/out" && grep -q '^HTTP/' "$work/out"; then
        ok=yes
        pass approved "$unit $ep: TLS 1.3, TLS_AES_256_GCM_SHA384, P-256, client certificate, server certificate verified"
    else
        fail approved "$unit $ep: TLS 1.3, TLS_AES_256_GCM_SHA384, P-256, client certificate ($(alert))"
    fi
    # refused: the endpoint completed the approved handshake above, answered nothing here, and sent
    # a TLS alert, which is the evidence. Without the approved handshake a failed connection proves
    # nothing about what the endpoint refuses.
    refused() { # what
        local why
        why=$(alert)
        if [ "$ok" != yes ]; then fail refused "$unit $ep: $1 (the approved handshake did not complete, so a refusal shows nothing)"
        elif grep -q '^HTTP/' "$work/out"; then fail refused "$unit $ep: $1 was answered"
        elif [ -z "$why" ]; then fail refused "$unit $ep: $1 (no TLS alert in the client's output)"
        else pass refused "$unit $ep: $1 ($why)"; fi
    }
    tls "$ep" -tls1_3 -ciphersuites TLS_CHACHA20_POLY1305_SHA256 -cert "$CERT" -key "$KEY"
    refused "TLS 1.3 offering only TLS_CHACHA20_POLY1305_SHA256"
    tls "$ep" -tls1_2 -cipher ECDHE-ECDSA-CHACHA20-POLY1305:ECDHE-RSA-CHACHA20-POLY1305 -cert "$CERT" -key "$KEY"
    refused "TLS 1.2 offering only ChaCha20-Poly1305"
    tls "$ep" -tls1_3 -groups X25519 -cert "$CERT" -key "$KEY"
    refused "a client offering only X25519"
    tls "$ep" -tls1_3 -ciphersuites TLS_AES_256_GCM_SHA384
    refused "a client with no certificate"
    # group (ADR 1305 decision 4: the module has no ML-KEM, so the hop's group is P-256). The client
    # offers X25519 first and P-256 second, as a default client does, so a server that took a group
    # outside the module would be seen taking X25519; then only groups outside the module, refused.
    tls "$ep" -tls1_3 -ciphersuites TLS_AES_256_GCM_SHA384 -groups X25519:P-256 -cert "$CERT" -key "$KEY"
    grp=$(grep -o -E '(Negotiated TLS1.3 group|Server Temp Key|Peer Temp Key): [^,]*(, [A-Za-z0-9_-]+)?' "$work/out" | head -1)
    if ! grep -q '^HTTP/' "$work/out"; then
        fail group "$unit $ep: a client offering X25519 then P-256 is answered ($(alert))"
    else
        case "$grp" in
        *prime256v1* | *P-256* | *secp256r1*)
            pass group "$unit $ep: offered X25519 then P-256, P-256 negotiated: OpenSSL FIPS Provider ${v:-3.1.2} has no ML-KEM ($grp)" ;;
        *) fail group "$unit $ep: offered X25519 then P-256, P-256 negotiated (${grp:-not reported})" ;;
        esac
    fi
    tls "$ep" -tls1_3 -ciphersuites TLS_AES_256_GCM_SHA384 -groups X25519:X448 -cert "$CERT" -key "$KEY"
    why=$(alert)
    if [ "$ok" != yes ]; then fail group "$unit $ep: offered only X25519 and X448, refused (the approved handshake did not complete, so a refusal shows nothing)"
    elif grep -q '^HTTP/' "$work/out"; then fail group "$unit $ep: offered only X25519 and X448, and was answered"
    elif [ -z "$why" ]; then fail group "$unit $ep: offered only X25519 and X448, refused (no TLS alert in the client's output)"
    else pass group "$unit $ep: offered only X25519 and X448, refused ($why)"; fi
done

n=$(echo "$failed_parts" | wc -w | tr -d ' ')
if [ "$n" = 0 ]; then
    echo "fips-probe --host: every part passed"
    exit 0
fi
echo "fips-probe --host: $n part(s) failed:$failed_parts"
exit 1
