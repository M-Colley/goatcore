#!/usr/bin/env bash
# Probe for the Traefik image built on the Go Cryptographic Module (row 8 of
# docs/design/validated-encryption-every-hop.md, probe spec in its section 2).
#
# Usage: ops/traefik-fips/tests/probe.sh <traefik-image>
#
# TRAEFIK_PROBE_GODEBUG, when set, is the GODEBUG both Traefik containers run
# with, as a compose file's environment sets it (GODEBUG=multipathtcp=0 in
# ops/compose/mgmt-host/docker-compose.yml); unset, they run with none.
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
#      snapshot CMVP certificate 5247 covers) and carries fips140=only in its
#      built-in DefaultGODEBUG, and the serving process's GODEBUG does not name
#      fips140, so that default is the one in force.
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
#      it first, on X25519MLKEM768 when it offers X25519MLKEM768 first (Go's
#      server takes the client's first post-quantum group when it carries a
#      key share for it), and on P-256 when it offers P-256 only; on both names.
#   5. ACME issuance under fips140=only. A second Traefik, with a certificate
#      resolver shaped as traefik-acme/docker-compose.acme.yml.j2's `le`
#      (DNS-01, no keyType, so an RSA 4096 certificate key), obtains a
#      certificate from a lab ACME server, Pebble, and serves it. lego's
#      `httpreq` DNS provider stands in for `cloudflare`, an HTTP API client
#      as `cloudflare` is: it posts the TXT record to tests/dnsadapter, which
#      sets it on pebble-challtestsrv, and that answers Pebble's DNS-01
#      lookup. The account key, the signed ACME requests, the TLS client to
#      the ACME server, the CSR and the stored certificate all run in the
#      module in approved mode.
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
ACME_PORT="${TRAEFIK_PROBE_ACME_PORT:-$((PORT + 1))}"
# Pebble v2.10.3: the lab ACME server and its DNS test server.
PEBBLE_IMAGE="${PEBBLE_IMAGE:-ghcr.io/letsencrypt/pebble:2.10.3@sha256:0c81f05db371f436c97fb894bd6d2ab8fc9c8e2ce40f8bef8a8e15941bcd75ef}"
CHALLTESTSRV_IMAGE="${CHALLTESTSRV_IMAGE:-ghcr.io/letsencrypt/pebble-challtestsrv:2.10.3@sha256:0152c8cb506e2ecba2900ed47d23932e27e3e6575a7d2c8ef93c7719ee3dea4c}"
ACME_NAME="acme.zagros.example"
GODEBUG_ARGS=()
[ -z "${TRAEFIK_PROBE_GODEBUG+x}" ] || GODEBUG_ARGS=(-e "GODEBUG=$TRAEFIK_PROBE_GODEBUG")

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
        for c in "$TAG" "$TAG-acme" "$TAG-pebble" "$TAG-challtestsrv" "$TAG-dnsadapter"; do
            echo "--- last log lines: $c"
            docker logs --tail 40 "$c" 2>&1 || true
        done
    fi
    docker rm -f "$TAG" "$TAG-acme" "$TAG-pebble" "$TAG-challtestsrv" "$TAG-dnsadapter" >/dev/null 2>&1 || true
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
    -p "127.0.0.1:${PORT}:8443" -v "$WORK/etc:/etc/traefik:ro" ${GODEBUG_ARGS[@]+"${GODEBUG_ARGS[@]}"} \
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
if grep -a -q -E "$(printf '\tDefaultGODEBUG=')(.*,)?fips140=only(,|\$)" "$WORK/traefik.bin"; then
    pass "traefik binary carries fips140=only in its built-in DefaultGODEBUG"
else
    fail "traefik binary does not carry fips140=only in its built-in DefaultGODEBUG"
fi
env_godebug() { # <container>: the serving process's GODEBUG, or nothing
    docker exec "$1" cat /proc/1/environ | tr '\0' '\n' | sed -n 's/^GODEBUG=//p'
}
check_env() { # <container> <what>
    g="$(env_godebug "$1")"
    if printf '%s\n' "$g" | tr ',' '\n' | grep -q '^fips140='; then
        fail "$2 runs with GODEBUG='$g', which overrides the built-in fips140=only"
    else
        pass "$2 runs with GODEBUG='$g', so the built-in fips140=only is in force"
    fi
}
check_env "$TAG" "traefik serving process"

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
    [ "$got" = "X25519MLKEM768" ] \
        && pass "$name negotiates X25519MLKEM768 with a FIPS client offering it first" \
        || fail "$name with a FIPS client offering X25519MLKEM768 then SecP256r1MLKEM768 ended on '${got}'"

    got="$(group_of CurveP256 "$name")"
    [ "$got" = "CurveP256" ] \
        && pass "$name still accepts a FIPS client offering P-256 only" \
        || fail "$name with a FIPS client offering P-256 only ended on '${got}'"
done
if [ "$FAILS" -ne 0 ]; then
    echo "--- FIPS client output"
    printf '%s\n' "$GROUPS_OUT" | tail -40
fi

# --- 5. ACME issuance -------------------------------------------------------
mkdir -p "$WORK/acme" "$WORK/acme-data"
cid="$(docker create "$PEBBLE_IMAGE")"
docker cp -q "$cid:/test/certs/pebble.minica.pem" "$WORK/acme/pebble.minica.pem"
docker rm "$cid" >/dev/null
cat > "$WORK/acme/traefik.yml" <<'YML'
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
certificatesResolvers:
  le:
    acme:
      email: probe@example.org
      storage: /data/acme.json
      caServer: https://pebble:14000/dir
      dnsChallenge:
        provider: httpreq
        resolvers: ["challtestsrv:8053"]
        propagation:
          disableChecks: true
          delayBeforeChecks: 1s
log:
  level: INFO
YML
printf '%s\n' 'http:' '  routers:' '    acme:' \
    "      rule: \"Host(\`${ACME_NAME}\`)\"" \
    '      entryPoints: [websecure]' '      service: ping@internal' \
    '      tls:' '        certResolver: le' > "$WORK/acme/dynamic.yml"
chmod 0644 "$WORK/acme/traefik.yml" "$WORK/acme/dynamic.yml" "$WORK/acme/pebble.minica.pem"

docker run -d --name "$TAG-challtestsrv" --network "$NET" --network-alias challtestsrv \
    "$CHALLTESTSRV_IMAGE" -management :8055 -dnsserver :8053 \
    -http01 "" -https01 "" -tlsalpn01 "" -doh "" >/dev/null
docker run -d --name "$TAG-dnsadapter" --network "$NET" --network-alias dnsadapter \
    -v "$HERE/dnsadapter:/src:ro" -e CHALLTESTSRV=http://challtestsrv:8055 \
    -e GOTOOLCHAIN=local -e CGO_ENABLED=0 -e GOFLAGS=-trimpath \
    "$GO_IMAGE" sh -c 'go build -o /tmp/dnsadapter /src/main.go && exec /tmp/dnsadapter' >/dev/null
i=0
until docker logs "$TAG-dnsadapter" 2>&1 | grep -q 'dnsadapter: listening'; do
    i=$((i + 1)); [ "$i" -lt 120 ] || die "the lab DNS adapter did not start"; sleep 1
done
docker run -d --name "$TAG-pebble" --network "$NET" --network-alias pebble \
    -e PEBBLE_VA_NOSLEEP=1 -e PEBBLE_WFE_NONCEREJECT=0 \
    "$PEBBLE_IMAGE" -config /test/config/pebble-config.json -dnsserver challtestsrv:8053 >/dev/null
docker run -d --name "$TAG-acme" --network "$NET" \
    -p "127.0.0.1:${ACME_PORT}:8443" -e HTTPREQ_ENDPOINT=http://dnsadapter:8080 \
    -e LEGO_CA_CERTIFICATES=/etc/traefik/pebble.minica.pem \
    -v "$WORK/acme:/etc/traefik:ro" -v "$WORK/acme-data:/data" ${GODEBUG_ARGS[@]+"${GODEBUG_ARGS[@]}"} \
    "$IMAGE" --configFile=/etc/traefik/traefik.yml >/dev/null

issuer=""
i=0
while [ "$i" -lt 90 ]; do
    issuer="$(openssl s_client -connect "127.0.0.1:${ACME_PORT}" -servername "$ACME_NAME" </dev/null 2>/dev/null \
        | openssl x509 -noout -issuer 2>/dev/null || true)"
    case "$issuer" in *Pebble*) break ;; esac
    i=$((i + 1)); sleep 2
done
case "$issuer" in
    *Pebble*) pass "traefik obtained and serves an ACME certificate for $ACME_NAME by DNS-01 ($issuer)" ;;
    *)        fail "traefik did not obtain an ACME certificate for $ACME_NAME (served issuer: '${issuer}')" ;;
esac
check_env "$TAG-acme" "the ACME traefik"
# The resolver sets no keyType, as the front door's does not, so the
# certificate key is lego's default, RSA 4096.
certkey="$(openssl s_client -connect "127.0.0.1:${ACME_PORT}" -servername "$ACME_NAME" </dev/null 2>/dev/null \
    | openssl x509 -noout -text 2>/dev/null | grep -E 'Public Key Algorithm|Public-Key:' | tr -s ' ' | tr '\n' ' ')"
case "$certkey" in
    *rsaEncryption*"(4096 bit)"*) pass "the ACME certificate's key is RSA 4096, the resolver's default" ;;
    *) fail "the ACME certificate's key is not RSA 4096 (${certkey})" ;;
esac
if docker logs "$TAG-acme" 2>&1 | grep -qiE 'fips|panic'; then
    fail "the ACME traefik logged a FIPS refusal or a panic"
    docker logs "$TAG-acme" 2>&1 | grep -iE 'fips|panic' | head -5
else
    pass "the ACME traefik logged no FIPS refusal and no panic"
fi

# --- verdict ----------------------------------------------------------------
if [ "$FAILS" -ne 0 ]; then
    echo "traefik-fips probe: $FAILS check(s) failed"
    exit 1
fi
echo "traefik-fips probe: every check passed"
