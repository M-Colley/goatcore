#!/usr/bin/env bash
# Probe for the NetBird management image built on the Go Cryptographic Module
# (the Dockerfile's `fips` target; row 8 of
# docs/design/validated-encryption-every-hop.md, probe spec in its section 2).
#
# Usage: ops/netbird/tests/fips-probe.sh <netbird-mgmt-fips image>
#
# It starts management on a SQLite store with TLS on its HTTP and gRPC
# listener (HttpConfig.CertFile and CertKey, an ECDSA P-256 certificate from a
# CA the probe makes), and proves, against the running container:
#   1. The module. The binary was built with GOFIPS140=v1.0.0-c2097c7c (the
#      snapshot CMVP certificate 5247 covers), and the management process
#      (PID 1 after the entrypoint's exec) runs with the image's
#      GODEBUG=fips140 mode, read from its own environment.
#   2. The listener accepts an approved handshake: TLS 1.3 with
#      TLS_AES_256_GCM_SHA384 over ECDHE P-256 connects, the certificate
#      verifies against the CA, and the REST API answers through it.
#   3. The listener refuses what it must: TLS 1.3 offering only
#      TLS_CHACHA20_POLY1305_SHA256 and TLS 1.2 offering only
#      ECDHE-ECDSA-CHACHA20-POLY1305. The same image run with
#      GODEBUG=fips140=off accepts both (checked here too), so the refusal is
#      the module enforcing approved mode. Key exchange offering only X25519 is
#      refused in both modes: the listener's group list
#      (fips-listener-tls.patch) does not hold it.
#   4. The key-exchange group a TLS client in FIPS mode (tests/tlsgroup, built
#      with GOFIPS140, run with GODEBUG=fips140=only) ends on. The listener
#      offers SecP256r1MLKEM768, P-256 and P-384 (ADR 1305 decision 1):
#      offering SecP256r1MLKEM768 first, SecP256r1MLKEM768; offering
#      X25519MLKEM768 first and SecP256r1MLKEM768 second, SecP256r1MLKEM768;
#      offering X25519MLKEM768 alone, refused; offering P-256 only, P-256;
#      offering P-384 only, P-384.
#   5. Client certificates. With GOAT_TLS_CLIENT_CA_FILE and
#      GOAT_TLS_CLIENT_SPIFFE_IDS set, the REST API answers a client whose
#      certificate chains to the bundle and carries a listed SPIFFE ID, and
#      the handshake fails with no client certificate, with an unlisted SPIFFE
#      ID, and over TLS 1.2. With only one of the two set, management does not
#      start.
# Management end to end on this image (Postgres, signal, an account, the
# bootstrap service user and the REST API) is the mgmt-host-bootstrap
# integration test, which netbird-mgmt-fips-image.yml runs against it.
#
# Needs: docker, openssl, curl. Runs on bash 3.2.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
IMAGE="${1:?usage: fips-probe.sh <netbird-mgmt-fips image>}"
MODULE="v1.0.0-c2097c7c"
GO_IMAGE="${GO_IMAGE:-$(sed -n 's/^FROM \(golang:[^ ]*\) AS source$/\1/p' "$HERE/../Dockerfile")}"
[ -n "$GO_IMAGE" ] || { echo "FATAL no source-stage Go image in $HERE/../Dockerfile"; exit 1; }
PORT="${MGMT_FIPS_PROBE_PORT:-28443}"
NAME="mgmt.zagros.example"

TAG="netbird-fips-probe-$$"
WORK="$(mktemp -d)"
FAILS=0

pass() { printf 'PASS  %s\n' "$*"; }
fail() { printf 'FAIL  %s\n' "$*"; FAILS=$((FAILS + 1)); }
die() { printf 'FATAL %s\n' "$*"; exit 1; }

cleanup() {
    rc=$?
    if [ "$rc" -ne 0 ] || [ "$FAILS" -ne 0 ]; then
        for c in mgmt mgmt-off mgmt-mtls mgmt-half; do
            docker inspect "$TAG-$c" >/dev/null 2>&1 || continue
            echo "--- last log lines: $c"
            docker logs --tail 40 "$TAG-$c" 2>&1 || true
        done
    fi
    docker rm -f "$TAG-mgmt" "$TAG-mgmt-off" "$TAG-mgmt-mtls" "$TAG-mgmt-half" >/dev/null 2>&1 || true
    rm -rf "$WORK"
}
trap cleanup EXIT

# The image's mode is its own setting; the probe checks the process runs it.
MODE="$(docker image inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$IMAGE" | sed -n 's/^GODEBUG=fips140=//p')"
case "$MODE" in
    on|only) ;;
    *) die "image $IMAGE sets no GODEBUG=fips140=on or only (got '${MODE}')" ;;
esac

# --- certificates and configuration ------------------------------------------
mkdir -p "$WORK/cfg" "$WORK/marker" "$WORK/cli"
openssl ecparam -name prime256v1 -genkey -noout -out "$WORK/cfg/ca.key" 2>/dev/null
openssl req -x509 -new -key "$WORK/cfg/ca.key" -subj /CN=probe-ca -days 1 -out "$WORK/cfg/ca.pem" 2>/dev/null
openssl ecparam -name prime256v1 -genkey -noout -out "$WORK/cfg/srv.key" 2>/dev/null
openssl req -new -key "$WORK/cfg/srv.key" -subj "/CN=$NAME" -out "$WORK/cfg/srv.csr" 2>/dev/null
printf 'subjectAltName=DNS:%s\n' "$NAME" > "$WORK/cfg/ext"
openssl x509 -req -in "$WORK/cfg/srv.csr" -CA "$WORK/cfg/ca.pem" -CAkey "$WORK/cfg/ca.key" \
    -CAcreateserial -days 1 -extfile "$WORK/cfg/ext" -out "$WORK/cfg/srv.pem" 2>/dev/null
STORE_ENC="$(openssl rand -base64 32)"
cat > "$WORK/cfg/management.json" <<JSON
{
  "DataStoreEncryptionKey": "$STORE_ENC",
  "DisableDefaultPolicy": true,
  "Stuns": [],
  "TURNConfig": {"TimeBasedCredentials": false, "CredentialsTTL": "12h0m0s", "Secret": "probe-unused", "Turns": []},
  "Relay": {"Addresses": ["rels://relay.zagros.example:443"], "CredentialsTTL": "24h", "Secret": "probe-unused"},
  "Signal": {"Proto": "https", "URI": "signal.zagros.example:443", "Username": "", "Password": null},
  "ReverseZone": "in-addr.arpa.",
  "Datadir": "/var/lib/netbird",
  "HttpConfig": {"Address": "0.0.0.0:443", "LetsEncryptDomain": "", "CertFile": "/cfg/srv.pem", "CertKey": "/cfg/srv.key",
                 "AuthAudience": "", "AuthIssuer": "", "OIDCConfigEndpoint": "", "IdpSignKeyRefreshEnabled": false},
  "StoreConfig": {"Engine": "sqlite"},
  "IdpManagerConfig": {"ManagerType": "none"}
}
JSON
chmod 0755 "$WORK/cfg" "$WORK/marker"
chmod 0644 "$WORK/cfg/"*
: > "$WORK/marker/migrations.allow"

start_mgmt() { # <name> <host port> [docker run args...]
    n="$1"; p="$2"; shift 2
    docker run -d --name "$TAG-$n" -p "127.0.0.1:$p:443" "$@" \
        -e NB_DISABLE_GEOLOCATION=true -e NETBIRD_MIGRATION_MARKER=/opt/netbird-ha/migrations.allow \
        -v "$WORK/cfg:/cfg:ro" -v "$WORK/cfg/management.json:/etc/netbird/management.json:ro" \
        -v "$WORK/marker:/opt/netbird-ha" \
        "$IMAGE" management --log-file console >/dev/null
}
api_code() { # <host port>; the REST API's HTTP status through TLS, or 000
    curl -s -o /dev/null -w '%{http_code}' --max-time 5 --cacert "$WORK/cfg/ca.pem" \
        --resolve "$NAME:$1:127.0.0.1" "https://$NAME:$1/api/users" 2>/dev/null || true
}
wait_api() { # <name> <host port>
    i=0
    while :; do
        [ "$(docker inspect -f '{{.State.Running}}' "$TAG-$1" 2>/dev/null)" = true ] || return 1
        code="$(api_code "$2")"
        case "$code" in 000|"") ;; *) return 0 ;; esac
        i=$((i + 1)); [ "$i" -lt 90 ] || return 1; sleep 1
    done
}
tls() { # <host port> <openssl s_client args...>; the negotiated cipher, or nothing
    p="$1"; shift
    out="$(openssl s_client -connect "127.0.0.1:$p" -servername "$NAME" -CAfile "$WORK/cfg/ca.pem" \
        -verify_return_error "$@" </dev/null 2>&1 || true)"
    if printf '%s\n' "$out" | grep -q 'Verify return code: 0 (ok)'; then
        printf '%s\n' "$out" | sed -n 's/.*Cipher is \([A-Z0-9_-]*\).*/\1/p' | grep -v '^0000$' | head -1
    fi
}

start_mgmt mgmt "$PORT"
wait_api mgmt "$PORT" || die "management did not answer its REST API over TLS"
pass "management answers its REST API over TLS on a SQLite store (HTTP $(api_code "$PORT"))"

# --- 1. the module -----------------------------------------------------------
docker cp -q "$TAG-mgmt:/usr/local/bin/netbird-mgmt" "$WORK/netbird-mgmt.bin"
if grep -a -q -F "$(printf '\tGOFIPS140=%s' "$MODULE")" "$WORK/netbird-mgmt.bin"; then
    pass "netbird-mgmt binary built with GOFIPS140=$MODULE"
else
    fail "netbird-mgmt binary does not carry GOFIPS140=$MODULE"
fi
rm -f "$WORK/netbird-mgmt.bin"
pid1="$(docker exec "$TAG-mgmt" cat /proc/1/cmdline | tr '\0' ' ')"
case "$pid1" in
    /usr/local/bin/netbird-mgmt\ management*) pass "PID 1 is netbird-mgmt (the entrypoint exec'd it)" ;;
    *) fail "PID 1 is '$pid1', not netbird-mgmt" ;;
esac
if docker exec "$TAG-mgmt" cat /proc/1/environ | tr '\0' '\n' | grep -qx "GODEBUG=fips140=$MODE"; then
    pass "management process runs with GODEBUG=fips140=$MODE"
else
    fail "management process does not run with GODEBUG=fips140=$MODE"
fi

# --- 2 and 3. the listener ---------------------------------------------------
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
got="$(tls "$PORT" -tls1_3 -ciphersuites TLS_AES_256_GCM_SHA384 -groups P-384)"
[ "$got" = "TLS_AES_256_GCM_SHA384" ] \
    && pass "listener accepts TLS 1.3 AES-256-GCM over P-384" \
    || fail "listener did not complete TLS 1.3 AES-256-GCM over P-384 (got '${got}')"

# The control: the same binary outside approved mode accepts both ChaCha20
# offers; X25519 stays refused, by the listener's group list.
OFF_PORT=$((PORT + 1))
start_mgmt mgmt-off "$OFF_PORT" -e GODEBUG=fips140=off
if wait_api mgmt-off "$OFF_PORT"; then
    a="$(tls "$OFF_PORT" -tls1_3 -ciphersuites TLS_CHACHA20_POLY1305_SHA256 -groups P-256)"
    b="$(tls "$OFF_PORT" -tls1_2 -cipher ECDHE-ECDSA-CHACHA20-POLY1305)"
    c="$(tls "$OFF_PORT" -tls1_3 -ciphersuites TLS_AES_256_GCM_SHA384 -groups X25519)"
    if [ -n "$a" ] && [ -n "$b" ]; then
        pass "control: with GODEBUG=fips140=off the same image accepts both ChaCha20 offers"
    else
        fail "control: with GODEBUG=fips140=off the image refused a ChaCha20 offer ('$a' '$b')"
    fi
    [ -z "$c" ] && pass "control: with GODEBUG=fips140=off X25519-only key exchange is still refused (group list)" \
        || fail "control: with GODEBUG=fips140=off X25519-only key exchange was accepted ($c)"
else
    fail "control: management with GODEBUG=fips140=off did not answer"
fi
docker rm -f "$TAG-mgmt-off" >/dev/null 2>&1 || true

# --- 4. the key-exchange group -----------------------------------------------
OFFERS="SecP256r1MLKEM768,CurveP256 X25519MLKEM768,SecP256r1MLKEM768,CurveP256 X25519MLKEM768 CurveP256 CurveP384"
GROUPS_OUT="$(docker run --rm --network host \
    -v "$HERE/tlsgroup:/src:ro" -v "$WORK/cfg/ca.pem:/ca.pem:ro" \
    -e GOFIPS140="$MODULE" -e GOTOOLCHAIN=local -e CGO_ENABLED=0 -e OFFERS="$OFFERS" \
    -e NAME="$NAME" -e PORT="$PORT" "$GO_IMAGE" sh -c '
        go build -trimpath -o /tmp/tlsgroup /src/main.go || exit 3
        go version -m /tmp/tlsgroup | grep -q "GOFIPS140=$GOFIPS140" || { echo "client lacks GOFIPS140"; exit 3; }
        for offer in $OFFERS; do
            printf "%s " "$offer"
            GODEBUG=fips140=only /tmp/tlsgroup -ca /ca.pem -name "$NAME" -groups "$offer" "127.0.0.1:$PORT" || true
        done' 2>&1)" || true
group_of() { # <offer>
    printf '%s\n' "$GROUPS_OUT" | awk -v o="$1" '$1 == o { print $2; exit }'
}
got="$(group_of SecP256r1MLKEM768,CurveP256)"
[ "$got" = "SecP256r1MLKEM768" ] \
    && pass "negotiates SecP256r1MLKEM768 with a FIPS client offering it first" \
    || fail "with a FIPS client offering SecP256r1MLKEM768 first ended on '${got}'"
got="$(group_of X25519MLKEM768,SecP256r1MLKEM768,CurveP256)"
[ "$got" = "SecP256r1MLKEM768" ] \
    && pass "ends on SecP256r1MLKEM768 when a FIPS client offers X25519MLKEM768 ahead of it" \
    || fail "with a FIPS client offering X25519MLKEM768 then SecP256r1MLKEM768 ended on '${got}'"
got="$(group_of X25519MLKEM768)"
[ "$got" = "error" ] \
    && pass "refuses a FIPS client offering X25519MLKEM768 alone" \
    || fail "with a FIPS client offering X25519MLKEM768 alone ended on '${got}'"
got="$(group_of CurveP256)"
[ "$got" = "CurveP256" ] \
    && pass "accepts a FIPS client offering P-256 only" \
    || fail "with a FIPS client offering P-256 only ended on '${got}'"
got="$(group_of CurveP384)"
[ "$got" = "CurveP384" ] \
    && pass "accepts a FIPS client offering P-384 only" \
    || fail "with a FIPS client offering P-384 only ended on '${got}'"
if [ "$FAILS" -ne 0 ]; then
    echo "--- FIPS client output"
    printf '%s\n' "$GROUPS_OUT" | tail -20
fi

# --- 5. client certificates -------------------------------------------------
TD="zagros.example"
client_cert() { # <file stem> <SPIFFE ID>
    openssl ecparam -name prime256v1 -genkey -noout -out "$WORK/cli/$1.key" 2>/dev/null
    openssl req -new -key "$WORK/cli/$1.key" -subj "/CN=$1" -out "$WORK/cli/$1.csr" 2>/dev/null
    printf 'subjectAltName=URI:%s\nextendedKeyUsage=clientAuth\n' "$2" > "$WORK/cli/$1.ext"
    openssl x509 -req -in "$WORK/cli/$1.csr" -CA "$WORK/cfg/ca.pem" -CAkey "$WORK/cfg/ca.key" \
        -CAcreateserial -days 1 -extfile "$WORK/cli/$1.ext" -out "$WORK/cli/$1.pem" 2>/dev/null
}
client_cert traefik "spiffe://$TD/traefik"
client_cert intruder "spiffe://$TD/intruder"
mtls_code() { # <host port> [curl args...]; the REST API's HTTP status, or 000
    p="$1"; shift
    curl -s -o /dev/null -w '%{http_code}' --max-time 5 --cacert "$WORK/cfg/ca.pem" "$@" \
        --resolve "$NAME:$p:127.0.0.1" "https://$NAME:$p/api/users" 2>/dev/null || true
}
MTLS_PORT=$((PORT + 2))
start_mgmt mgmt-mtls "$MTLS_PORT" \
    -e GOAT_TLS_CLIENT_CA_FILE=/cfg/ca.pem -e GOAT_TLS_CLIENT_SPIFFE_IDS="spiffe://$TD/traefik"
i=0
while :; do
    code="$(mtls_code "$MTLS_PORT" --cert "$WORK/cli/traefik.pem" --key "$WORK/cli/traefik.key")"
    case "$code" in 000|"") ;; *) break ;; esac
    [ "$(docker inspect -f '{{.State.Running}}' "$TAG-mgmt-mtls" 2>/dev/null)" = true ] || break
    i=$((i + 1)); [ "$i" -lt 90 ] || break; sleep 1
done
case "$code" in
    000|"") fail "client auth: the REST API did not answer a client with a listed SPIFFE ID" ;;
    *) pass "client auth: the REST API answers a client certificate carrying spiffe://$TD/traefik (HTTP $code)" ;;
esac
code="$(mtls_code "$MTLS_PORT")"
[ "$code" = 000 ] && pass "client auth: a client with no certificate is refused" \
    || fail "client auth: a client with no certificate got HTTP $code"
code="$(mtls_code "$MTLS_PORT" --cert "$WORK/cli/intruder.pem" --key "$WORK/cli/intruder.key")"
[ "$code" = 000 ] && pass "client auth: a certificate carrying an unlisted SPIFFE ID is refused" \
    || fail "client auth: a certificate carrying spiffe://$TD/intruder got HTTP $code"
code="$(mtls_code "$MTLS_PORT" --tls-max 1.2 --cert "$WORK/cli/traefik.pem" --key "$WORK/cli/traefik.key")"
[ "$code" = 000 ] && pass "client auth: TLS 1.2 is refused when client certificates are required" \
    || fail "client auth: TLS 1.2 with a listed SPIFFE ID got HTTP $code"
docker rm -f "$TAG-mgmt-mtls" >/dev/null 2>&1 || true

start_mgmt mgmt-half "$((PORT + 3))" -e GOAT_TLS_CLIENT_CA_FILE=/cfg/ca.pem
i=0
while [ "$(docker inspect -f '{{.State.Status}}' "$TAG-mgmt-half" 2>/dev/null)" != exited ]; do
    i=$((i + 1)); [ "$i" -lt 90 ] || break; sleep 1
done
if [ "$(docker inspect -f '{{.State.Status}}' "$TAG-mgmt-half" 2>/dev/null)" = exited ]; then
    half_rc="$(docker inspect -f '{{.State.ExitCode}}' "$TAG-mgmt-half")"
else
    half_rc=running
fi
half_log="$(docker logs "$TAG-mgmt-half" 2>&1 || true)"
if [ "$half_rc" != running ] && [ "$half_rc" != 0 ] \
    && printf '%s\n' "$half_log" | grep -q 'set together or not at all'; then
    pass "client auth: GOAT_TLS_CLIENT_CA_FILE without GOAT_TLS_CLIENT_SPIFFE_IDS stops management (exit $half_rc)"
else
    fail "client auth: management with only GOAT_TLS_CLIENT_CA_FILE set did not stop naming the pair (exit: $half_rc)"
    printf '%s\n' "$half_log" | tail -15
fi
docker rm -f "$TAG-mgmt-half" >/dev/null 2>&1 || true

if docker logs "$TAG-mgmt" 2>&1 | grep -E -i 'panic|fips140|not allowed in FIPS' >"$WORK/fipslog"; then
    fail "management log names a FIPS refusal or a panic: $(head -3 "$WORK/fipslog" | tr '\n' ' ')"
else
    pass "management log has no FIPS refusal and no panic"
fi

if [ "$FAILS" -ne 0 ]; then
    echo "netbird-mgmt fips probe: $FAILS check(s) failed"
    exit 1
fi
echo "netbird-mgmt fips probe: all checks passed (GODEBUG=fips140=$MODE)"
