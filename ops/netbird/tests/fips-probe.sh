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
#      TLS_CHACHA20_POLY1305_SHA256, TLS 1.2 offering only
#      ECDHE-ECDSA-CHACHA20-POLY1305, and key exchange offering only X25519.
#      The same image run with GODEBUG=fips140=off accepts all three (checked
#      here too), so the refusal is the module enforcing approved mode.
#   4. The key-exchange group a TLS client in FIPS mode (tests/tlsgroup, built
#      with GOFIPS140, run with GODEBUG=fips140=only) ends on: offering
#      SecP256r1MLKEM768 first, SecP256r1MLKEM768 (ADR 1305 decision 5,
#      step 1: the server accepts it); offering X25519MLKEM768 first and
#      SecP256r1MLKEM768 second, X25519MLKEM768 (a Go 1.26 server holding both
#      picks X25519MLKEM768); offering X25519MLKEM768 alone, X25519MLKEM768
#      (management sets no group list, so it keeps the groups it accepted
#      before until step 3 of the same decision drops X25519MLKEM768);
#      offering P-256 only, P-256.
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
        for c in mgmt mgmt-off; do
            docker inspect "$TAG-$c" >/dev/null 2>&1 || continue
            echo "--- last log lines: $c"
            docker logs --tail 40 "$TAG-$c" 2>&1 || true
        done
    fi
    docker rm -f "$TAG-mgmt" "$TAG-mgmt-off" >/dev/null 2>&1 || true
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

# The control: the same binary outside approved mode accepts all three.
OFF_PORT=$((PORT + 1))
start_mgmt mgmt-off "$OFF_PORT" -e GODEBUG=fips140=off
if wait_api mgmt-off "$OFF_PORT"; then
    a="$(tls "$OFF_PORT" -tls1_3 -ciphersuites TLS_CHACHA20_POLY1305_SHA256 -groups P-256)"
    b="$(tls "$OFF_PORT" -tls1_2 -cipher ECDHE-ECDSA-CHACHA20-POLY1305)"
    c="$(tls "$OFF_PORT" -tls1_3 -ciphersuites TLS_AES_256_GCM_SHA384 -groups X25519)"
    if [ -n "$a" ] && [ -n "$b" ] && [ -n "$c" ]; then
        pass "control: with GODEBUG=fips140=off the same image accepts all three"
    else
        fail "control: with GODEBUG=fips140=off the image refused one of the three ('$a' '$b' '$c')"
    fi
else
    fail "control: management with GODEBUG=fips140=off did not answer"
fi
docker rm -f "$TAG-mgmt-off" >/dev/null 2>&1 || true

# --- 4. the key-exchange group -----------------------------------------------
OFFERS="SecP256r1MLKEM768,CurveP256 X25519MLKEM768,SecP256r1MLKEM768,CurveP256 X25519MLKEM768 CurveP256"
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
[ "$got" = "X25519MLKEM768" ] \
    && pass "picks X25519MLKEM768 when a FIPS client offers it ahead of SecP256r1MLKEM768" \
    || fail "with a FIPS client offering X25519MLKEM768 then SecP256r1MLKEM768 ended on '${got}'"
got="$(group_of X25519MLKEM768)"
[ "$got" = "X25519MLKEM768" ] \
    && pass "still accepts a FIPS client offering X25519MLKEM768 alone" \
    || fail "with a FIPS client offering X25519MLKEM768 alone ended on '${got}'"
got="$(group_of CurveP256)"
[ "$got" = "CurveP256" ] \
    && pass "still accepts a FIPS client offering P-256 only" \
    || fail "with a FIPS client offering P-256 only ended on '${got}'"
if [ "$FAILS" -ne 0 ]; then
    echo "--- FIPS client output"
    printf '%s\n' "$GROUPS_OUT" | tail -20
fi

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
