#!/usr/bin/env bash
# Probe for the Traefik image built on the Go Cryptographic Module (row 8 of
# docs/design/validated-encryption-every-hop.md, probe spec in its section 2).
#
# Usage: ops/traefik-fips/tests/probe.sh <traefik-image>
#
# It starts Traefik with one TLS entry point and two TLS option sets that
# mirror the ones goatcore renders, chosen by server name:
#
#   front.probe  the `default` option set (traefik-acme/mgmt-dynamic.yml.j2):
#                serves browsers and goat clients alike
#   mtls.probe   RequireAndVerifyClientCert, TLS 1.3, as crutch-mtls
#                (roles/goat-public-mtls-crutch) and zenoh-door-mtls
#                (traefik-acme/mgmt-dynamic.yml.j2): serves goat components
#
# Neither option set names a group or a cipher suite, which is how both
# templates ship. Against the running container it proves:
#   1. The module. The binary was built with GOFIPS140=v1.0.0-c2097c7c (the
#      snapshot CMVP certificate 5247 covers), and the serving process runs
#      with GODEBUG=fips140=only, read from the process's own environment.
#   2. The hop accepts an approved handshake. TLS 1.3 with
#      TLS_AES_256_GCM_SHA384 and ECDHE P-256 connects on both names and the
#      server certificate verifies; on mtls.probe, with a SPIFFE client
#      certificate, a request reaches the router behind it.
#   3. The hop refuses what it must. TLS 1.3 offering only
#      TLS_CHACHA20_POLY1305_SHA256, TLS 1.2 offering only
#      ECDHE-ECDSA-CHACHA20-POLY1305, and key exchange offering only X25519
#      are each refused, and on mtls.probe a client with no certificate gets
#      no response. A Go TLS server outside approved mode accepts the first
#      three, so the refusal is the module enforcing approved mode at runtime.
#   4. The key-exchange group (ADR 1305). A TLS client in FIPS mode
#      (tests/tlsgroup, built with GOFIPS140 and run with GODEBUG=fips140=only
#      in the Dockerfile's Go image) ends on SecP256r1MLKEM768 when it offers
#      it first, on a hybrid post-quantum group when it offers X25519MLKEM768
#      first, and on P-256 when it offers P-256 only; on both names.
#
# Needs: docker, openssl, curl. Runs on bash 3.2.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"

IMAGE="${1:?usage: probe.sh <traefik-image>}"
MODULE="v1.0.0-c2097c7c"
# The FIPS client is built in the same Go image as the Traefik binary.
GO_IMAGE="${GO_IMAGE:-$(sed -n 's/^FROM \(golang:[^ ]*\) AS build$/\1/p' "$HERE/../Dockerfile")}"
[ -n "$GO_IMAGE" ] || { echo "FATAL no build image in $HERE/../Dockerfile"; exit 1; }
PORT="${TRAEFIK_PROBE_PORT:-24843}"

TAG="traefik-fips-probe-$$"
WORK="$(mktemp -d)"
NET="$TAG"
FAILS=0

pass() { printf 'PASS  %s\n' "$*"; }
fail() { printf 'FAIL  %s\n' "$*"; FAILS=$((FAILS + 1)); }
die() { printf 'FATAL %s\n' "$*"; exit 1; }

cleanup() {
    rc=$?
    if [ "$rc" -ne 0 ] || [ "$FAILS" -ne 0 ]; then
        echo "--- last log lines: traefik"
        docker logs --tail 40 "$TAG" 2>&1 || true
    fi
    docker rm -f "$TAG" >/dev/null 2>&1 || true
    docker network rm "$NET" >/dev/null 2>&1 || true
    rm -rf "$WORK"
}
trap cleanup EXIT

# --- certificates: a throwaway CA, one server and one SPIFFE client certificate
cd "$WORK"
mkdir -p etc
openssl ecparam -name prime256v1 -genkey -noout -out ca.key 2>/dev/null
openssl req -x509 -new -key ca.key -sha256 -days 1 -subj "/CN=traefik-fips-probe CA" -out etc/ca.pem 2>/dev/null
openssl ecparam -name prime256v1 -genkey -noout -out etc/tls.key 2>/dev/null
openssl req -new -key etc/tls.key -subj "/CN=traefik-fips-probe" -out tls.csr 2>/dev/null
printf 'subjectAltName=DNS:front.probe,DNS:mtls.probe\nextendedKeyUsage=serverAuth\n' > srv.cnf
openssl x509 -req -in tls.csr -CA etc/ca.pem -CAkey ca.key -CAcreateserial -days 1 -sha256 \
    -extfile srv.cnf -out etc/tls.crt 2>/dev/null
openssl ecparam -name prime256v1 -genkey -noout -out client.key 2>/dev/null
openssl req -new -key client.key -subj "/O=SPIRE" -out client.csr 2>/dev/null
printf 'subjectAltName=URI:spiffe://zagros.example/probe\nextendedKeyUsage=clientAuth\n' > cli.cnf
openssl x509 -req -in client.csr -CA etc/ca.pem -CAkey ca.key -CAcreateserial -days 1 -sha256 \
    -extfile cli.cnf -out client.crt 2>/dev/null
chmod 0644 etc/* client.key client.crt

# --- configuration ----------------------------------------------------------
cat > etc/traefik.yml <<'EOF'
global:
  checkNewVersion: false
  sendAnonymousUsage: false
entryPoints:
  websecure:
    address: ":8443"
ping:
  manualRouting: true
providers:
  file:
    filename: /etc/traefik/dynamic.yml
log:
  level: WARN
EOF
cat > etc/dynamic.yml <<'EOF'
tls:
  stores:
    default:
      defaultCertificate:
        certFile: /etc/traefik/tls.crt
        keyFile: /etc/traefik/tls.key
  options:
    default:
      minVersion: VersionTLS12
    mtls:
      minVersion: VersionTLS13
      clientAuth:
        caFiles:
          - /etc/traefik/ca.pem
        clientAuthType: RequireAndVerifyClientCert
http:
  routers:
    front:
      rule: "Host(`front.probe`)"
      entryPoints: [websecure]
      service: ping@internal
      tls: {}
    mtls:
      rule: "Host(`mtls.probe`)"
      entryPoints: [websecure]
      service: ping@internal
      tls:
        options: mtls
EOF

# --- bring-up ---------------------------------------------------------------
docker network create "$NET" >/dev/null
docker run -d --name "$TAG" --network "$NET" --network-alias traefik \
    -p "127.0.0.1:${PORT}:8443" -v "$WORK/etc:/etc/traefik:ro" \
    "$IMAGE" --configFile=/etc/traefik/traefik.yml >/dev/null

C=(curl -sS --max-time 15 --cacert "$WORK/etc/ca.pem"
   --resolve "front.probe:${PORT}:127.0.0.1" --resolve "mtls.probe:${PORT}:127.0.0.1")
i=0
until [ "$("${C[@]}" "https://front.probe:${PORT}/ping" 2>/dev/null)" = "OK" ]; do
    i=$((i + 1))
    if [ "$i" -ge 60 ]; then
        "${C[@]}" "https://front.probe:${PORT}/ping" || true
        die "traefik did not answer over TLS"
    fi
    sleep 1
done
pass "traefik answers over TLS on front.probe"

# --- 1. the module ----------------------------------------------------------
cid="$(docker create "$IMAGE")"
docker cp -q "$cid:/usr/local/bin/traefik" "$WORK/traefik.bin"
docker rm "$cid" >/dev/null
if grep -a -q -F "$(printf '\tGOFIPS140=%s' "$MODULE")" "$WORK/traefik.bin"; then
    pass "traefik binary built with GOFIPS140=$MODULE"
else
    fail "traefik binary does not carry GOFIPS140=$MODULE"
fi
if docker exec "$TAG" cat /proc/1/environ | tr '\0' '\n' | grep -qx "GODEBUG=fips140=only"; then
    pass "traefik serving process runs with GODEBUG=fips140=only"
else
    fail "traefik serving process does not run with GODEBUG=fips140=only"
fi

# --- 2 and 3. the TLS hop ---------------------------------------------------
tls() { # <server name> <openssl s_client args...>; prints the negotiated cipher or nothing
    sni="$1"; shift
    out="$(openssl s_client -connect "127.0.0.1:${PORT}" -servername "$sni" \
        -CAfile "$WORK/etc/ca.pem" -verify_return_error "$@" </dev/null 2>&1 || true)"
    if printf '%s\n' "$out" | grep -q 'Verify return code: 0 (ok)'; then
        printf '%s\n' "$out" | sed -n 's/.*Cipher is \([A-Z0-9_-]*\).*/\1/p' | grep -v '^0000$' | head -1
    fi
}
CLIENT=(-cert "$WORK/client.crt" -key "$WORK/client.key")

for name in front.probe mtls.probe; do
    got="$(tls "$name" -tls1_3 -ciphersuites TLS_AES_256_GCM_SHA384 -groups P-256 "${CLIENT[@]}")"
    [ "$got" = "TLS_AES_256_GCM_SHA384" ] \
        && pass "$name accepts TLS 1.3 TLS_AES_256_GCM_SHA384 with P-256" \
        || fail "$name did not accept TLS 1.3 TLS_AES_256_GCM_SHA384 with P-256 (got '${got}')"

    got="$(tls "$name" -tls1_3 -ciphersuites TLS_CHACHA20_POLY1305_SHA256 -groups P-256 "${CLIENT[@]}")"
    [ -z "$got" ] && pass "$name refuses TLS 1.3 offering only ChaCha20-Poly1305" \
        || fail "$name accepted TLS 1.3 ChaCha20-Poly1305 ($got)"

    got="$(tls "$name" -tls1_2 -cipher ECDHE-ECDSA-CHACHA20-POLY1305 "${CLIENT[@]}")"
    [ -z "$got" ] && pass "$name refuses TLS 1.2 offering only ECDHE-ECDSA-CHACHA20-POLY1305" \
        || fail "$name accepted TLS 1.2 ChaCha20-Poly1305 ($got)"

    got="$(tls "$name" -tls1_3 -ciphersuites TLS_AES_256_GCM_SHA384 -groups X25519 "${CLIENT[@]}")"
    [ -z "$got" ] && pass "$name refuses X25519-only key exchange" \
        || fail "$name accepted X25519-only key exchange ($got)"
done

got="$("${C[@]}" --cert "$WORK/client.crt" --key "$WORK/client.key" "https://mtls.probe:${PORT}/ping" 2>/dev/null || true)"
[ "$got" = "OK" ] && pass "mtls.probe serves a request from a client with a SPIFFE certificate" \
    || fail "mtls.probe did not serve a client with a certificate (got '${got}')"
got="$("${C[@]}" "https://mtls.probe:${PORT}/ping" 2>/dev/null || true)"
[ -z "$got" ] && pass "mtls.probe gives no response to a client with no certificate" \
    || fail "mtls.probe answered a client with no certificate ('${got}')"

# --- 4. the key-exchange group ----------------------------------------------
# One container builds the client once and runs every offer against both
# names over the probe's network.
OFFERS="SecP256r1MLKEM768,CurveP256 X25519MLKEM768,SecP256r1MLKEM768,CurveP256 CurveP256"
GROUPS_OUT="$(docker run --rm --network "$NET" \
    -v "$HERE/tlsgroup:/src:ro" -v "$WORK/etc/ca.pem:/ca.pem:ro" \
    -v "$WORK/client.crt:/client.crt:ro" -v "$WORK/client.key:/client.key:ro" \
    -e GOFIPS140="$MODULE" -e GOTOOLCHAIN=local -e CGO_ENABLED=0 -e OFFERS="$OFFERS" \
    "$GO_IMAGE" sh -c '
        go build -trimpath -o /tmp/tlsgroup /src/main.go || exit 3
        go version -m /tmp/tlsgroup | grep -q "GOFIPS140=$GOFIPS140" || { echo "client lacks GOFIPS140"; exit 3; }
        for offer in $OFFERS; do
            GODEBUG=fips140=only /tmp/tlsgroup -ca /ca.pem -cert /client.crt -key /client.key -groups "$offer" \
                front.probe=traefik:8443/front.probe mtls.probe=traefik:8443/mtls.probe | sed "s/^/$offer /"
        done' 2>&1)" || true
group_of() { # <offer> <name>
    printf '%s\n' "$GROUPS_OUT" | awk -v o="$1" -v n="$2" '$1 == o && $2 == n { $1 = ""; $2 = ""; sub(/^  /, ""); print; exit }'
}
for name in front.probe mtls.probe; do
    got="$(group_of SecP256r1MLKEM768,CurveP256 "$name")"
    [ "$got" = "SecP256r1MLKEM768" ] \
        && pass "$name negotiates SecP256r1MLKEM768 with a FIPS client offering it first" \
        || fail "$name with a FIPS client offering SecP256r1MLKEM768 first ended on '${got}'"

    got="$(group_of X25519MLKEM768,SecP256r1MLKEM768,CurveP256 "$name")"
    case "$got" in
        X25519MLKEM768|SecP256r1MLKEM768)
            pass "$name negotiates a hybrid post-quantum group ($got) with a FIPS client offering X25519MLKEM768 first" ;;
        *)  fail "$name with a FIPS client offering X25519MLKEM768 then SecP256r1MLKEM768 ended on '${got}'" ;;
    esac

    got="$(group_of CurveP256 "$name")"
    [ "$got" = "CurveP256" ] \
        && pass "$name still accepts a FIPS client offering P-256 only" \
        || fail "$name with a FIPS client offering P-256 only ended on '${got}'"
done
if [ "$FAILS" -ne 0 ]; then
    echo "--- FIPS client output"
    printf '%s\n' "$GROUPS_OUT" | tail -40
fi

# --- verdict ----------------------------------------------------------------
if [ "$FAILS" -ne 0 ]; then
    echo "traefik-fips probe: $FAILS check(s) failed"
    exit 1
fi
echo "traefik-fips probe: every check passed"
