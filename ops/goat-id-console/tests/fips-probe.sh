#!/usr/bin/env bash
# fips-probe.sh — prove a goat-id-console image runs on the Go Cryptographic
# Module and that its SPIFFE mTLS listener negotiates only what it must.
#
#   fips-probe.sh <image>
#
# The probe every encrypted hop carries (docs/design/validated-encryption-every-hop.md
# §2, row 8; ADR 1302 decision 10, ADR 1305 decision 7):
#   1. The module: the image carries GODEBUG=fips140=only, both binaries carry
#      the build setting GOFIPS140=v1.0.0-c2097c7c, and the running console
#      logs "goat FIPS" with fips140_enabled and fips140_enforced true. The
#      console boots against Postgres (scram-sha-256) under fips140=only.
#   2. An approved handshake: TLS 1.3, TLS_AES_256_GCM_SHA384 over P-256 with a
#      valid SPIFFE client certificate, server certificate verified against
#      the trust bundle.
#   3. Refusals: ChaCha20-Poly1305 only, X25519 only, TLS 1.2, no client
#      certificate, a client certificate with a SPIFFE ID not allowed.
#   4. The key-exchange group, from a client in FIPS mode (tests/tlsclient,
#      built with GOFIPS140 and run with GODEBUG=fips140=only):
#      the listener accepts SecP256r1MLKEM768, P-256 and P-384 (ADR 1305
#      decision 1): SecP256r1MLKEM768 when the client offers it first and for
#      a client with Go's default list (after one HelloRetryRequest); P-256
#      and P-384 for clients offering only that group; X25519MLKEM768 alone is
#      refused.
#
# Needs: docker, openssl. Runs on bash 3.2. Exit 0 when every check passes.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
MODDIR="$(cd "$HERE/.." && pwd)"
REPO="$(cd "$MODDIR/../.." && pwd)"

IMAGE="${1:?usage: fips-probe.sh <image>}"
PG_IMAGE="${PG_IMAGE:-postgres:16.4@sha256:e62fbf9d3e2b49816a32c400ed2dba83e3b361e6833e624024309c35d334b412}"
MODULE="v1.0.0-c2097c7c"
# The FIPS client is built in the same Go image as the console.
GO_IMAGE="${GO_IMAGE:-$(sed -n 's/^FROM \(golang:[^ ]*\) AS build$/\1/p' "$MODDIR/Dockerfile")}"
[ -n "$GO_IMAGE" ] || { echo "FATAL no build image in $MODDIR/Dockerfile"; exit 1; }

TD="zagros.example"
CONSOLE_ID="spiffe://$TD/goat-id-console"
# tests/tlsclient verifies the server certificate for this name; the probe's
# certificate carries it beside the SPIFFE ID.
CONSOLE_DNS="goat-id-console.probe.invalid"
RUNNER_ID="spiffe://$TD/onboard-runner"
OTHER_ID="spiffe://$TD/not-the-runner"

TAG="idc-fips-probe-$$"
NET="$TAG"
WORK="$(mktemp -d)"
FAILS=0

pass() { printf 'PASS  %s\n' "$*"; }
fail() { printf 'FAIL  %s\n' "$*"; FAILS=$((FAILS + 1)); }
die() { printf 'FATAL %s\n' "$*"; exit 1; }

cleanup() {
    rc=$?
    if [ "$rc" -ne 0 ] || [ "$FAILS" -ne 0 ]; then
        echo "--- last log lines: console"
        docker logs --tail 40 "$TAG-console" 2>&1 || true
    fi
    docker rm -f "$TAG-console" "$TAG-pg" >/dev/null 2>&1 || true
    docker network rm "$NET" >/dev/null 2>&1 || true
    rm -rf "$WORK"
}
trap cleanup EXIT

# --- certificates: a throwaway trust bundle and SPIFFE-shaped ec-p256 leaves --
mkdir -p "$WORK/svid" "$WORK/client" "$WORK/bin"
openssl ecparam -name prime256v1 -genkey -noout -out "$WORK/ca.key" 2>/dev/null
openssl req -x509 -new -key "$WORK/ca.key" -sha256 -days 1 -subj "/CN=idc-fips-probe CA" \
    -out "$WORK/ca.pem" 2>/dev/null
leaf() { # <spiffe id> <cert out> <key out> [extra subjectAltName entry]
    openssl ecparam -name prime256v1 -genkey -noout -out "$3" 2>/dev/null
    openssl req -new -key "$3" -subj "/O=SPIRE" -out "$WORK/leaf.csr" 2>/dev/null
    printf 'subjectAltName=URI:%s%s\nextendedKeyUsage=serverAuth,clientAuth\nkeyUsage=critical,digitalSignature\n' "$1" \
        "${4:+,$4}" > "$WORK/leaf.ext"
    openssl x509 -req -in "$WORK/leaf.csr" -CA "$WORK/ca.pem" -CAkey "$WORK/ca.key" \
        -CAcreateserial -days 1 -sha256 -extfile "$WORK/leaf.ext" -out "$2" 2>/dev/null
}
leaf "$CONSOLE_ID" "$WORK/svid/goat-id-console-cert.pem" "$WORK/svid/goat-id-console-key.pem" "DNS:$CONSOLE_DNS"
cp "$WORK/ca.pem" "$WORK/svid/spire-bundle.pem"
leaf "$RUNNER_ID" "$WORK/client/runner.pem" "$WORK/client/runner.key"
leaf "$OTHER_ID" "$WORK/client/other.pem" "$WORK/client/other.key"
cp "$WORK/ca.pem" "$WORK/client/ca.pem"
# The console runs as 65532; the files are throwaway.
chmod 0755 "$WORK" "$WORK/svid" "$WORK/client" "$WORK/bin"
chmod 0644 "$WORK"/svid/* "$WORK"/client/*

# --- 1. the module: image settings and build settings -----------------------
env_line="$(docker image inspect --format '{{range .Config.Env}}{{println .}}{{end}}' "$IMAGE" | grep '^GODEBUG=' || true)"
[ "$env_line" = "GODEBUG=fips140=only" ] && pass "image runs with GODEBUG=fips140=only" \
    || fail "image GODEBUG is '${env_line}', want GODEBUG=fips140=only"
label="$(docker image inspect --format '{{index .Config.Labels "io.goat.fips140.cmvp"}}' "$IMAGE")"
[ "$label" = "5247" ] && pass "image labels the module's CMVP certificate 5247" \
    || fail "image label io.goat.fips140.cmvp is '${label}', want 5247"

cid="$(docker create "$IMAGE")"
for b in goat-id-console store-migrate; do
    docker cp "$cid:/usr/local/bin/$b" "$WORK/bin/$b" >/dev/null
done
docker rm "$cid" >/dev/null
for b in goat-id-console store-migrate; do
    if docker run --rm -v "$WORK/bin:/bin-under-test:ro" "$GO_IMAGE" \
        go version -m "/bin-under-test/$b" | grep -qx "	build	GOFIPS140=$MODULE"; then
        pass "$b is built with GOFIPS140=$MODULE"
    else
        fail "$b lacks the build setting GOFIPS140=$MODULE"
    fi
done

# --- the console, against Postgres, with the mTLS listener on -----------------
docker network create "$NET" >/dev/null
docker run -d --name "$TAG-pg" --network "$NET" -e POSTGRES_PASSWORD=probe "$PG_IMAGE" >/dev/null
for _ in $(seq 1 60); do
    docker exec "$TAG-pg" pg_isready -U postgres -h 127.0.0.1 >/dev/null 2>&1 && break
    sleep 1
done
docker exec "$TAG-pg" pg_isready -U postgres -h 127.0.0.1 >/dev/null 2>&1 || die "Postgres did not start"
for db in onboard org; do
    docker exec "$TAG-pg" psql -q -U postgres -c "CREATE DATABASE $db" >/dev/null
done

docker run -d --name "$TAG-console" --network "$NET" -p 127.0.0.1::9443 \
    -v "$WORK/svid:/svid:ro" \
    -v "$REPO/ops/permissions/group-permissions.yml:/etc/goat-id-console/group-permissions.yml:ro" \
    -e "ONBOARD_DB_DSN=postgres://postgres:probe@$TAG-pg:5432/onboard?sslmode=disable" \
    -e "ORG_DB_DSN=postgres://postgres:probe@$TAG-pg:5432/org?sslmode=disable" \
    -e MTLS_ONBOARD_ENABLED=true \
    -e "MTLS_ONBOARD_ALLOWED_CLIENT_IDS=$RUNNER_ID" \
    "$IMAGE" >/dev/null
up=""
for _ in $(seq 1 60); do
    if docker logs "$TAG-console" 2>&1 | grep -q '"msg":"mTLS onboarding listener"'; then up=1; break; fi
    [ "$(docker inspect -f '{{.State.Running}}' "$TAG-console")" = "true" ] || break
    sleep 1
done
[ -n "$up" ] && pass "console boots against Postgres under fips140=only and opens its mTLS listener" \
    || die "console did not open its mTLS listener"

fips_line="$(docker logs "$TAG-console" 2>&1 | grep '"msg":"goat FIPS"' | head -1 || true)"
for want in '"fips140_enabled":true' '"fips140_enforced":true' "\"gofips140\":\"$MODULE\""; do
    case "$fips_line" in
        *"$want"*) pass "the running console reports $want" ;;
        *) fail "the running console does not report $want (line: ${fips_line:-none})" ;;
    esac
done

# --- 2 and 3. handshakes from OpenSSL ---------------------------------------
PORT="$(docker port "$TAG-console" 9443/tcp | sed -n 's/^127\.0\.0\.1:\([0-9]*\)$/\1/p' | head -1)"
[ -n "$PORT" ] || die "no published port for 9443"
tls() { # <openssl s_client args...>; prints the negotiated cipher or nothing
    out="$(openssl s_client -connect "127.0.0.1:${PORT}" -CAfile "$WORK/ca.pem" -verify_return_error \
        "$@" </dev/null 2>&1 || true)"
    if printf '%s\n' "$out" | grep -q 'Verify return code: 0 (ok)'; then
        printf '%s\n' "$out" | sed -n 's/.*Cipher is \([A-Z0-9_-]*\).*/\1/p' | grep -v '^0000$' | head -1 || true
    fi
}
CLI="-cert $WORK/client/runner.pem -key $WORK/client/runner.key"

# shellcheck disable=SC2086 # CLI is two flag pairs
got="$(tls -tls1_3 -ciphersuites TLS_AES_256_GCM_SHA384 -groups P-256 $CLI)"
[ "$got" = "TLS_AES_256_GCM_SHA384" ] \
    && pass "accepts TLS 1.3 AES-256-GCM over P-256 with a SPIFFE client certificate, server certificate verified" \
    || fail "did not complete TLS 1.3 AES-256-GCM over P-256 (got '${got}')"
# shellcheck disable=SC2086
got="$(tls -tls1_3 -ciphersuites TLS_CHACHA20_POLY1305_SHA256 -groups P-256 $CLI)"
[ -z "$got" ] && pass "refuses TLS 1.3 ChaCha20-Poly1305" || fail "accepted TLS 1.3 ChaCha20-Poly1305 ($got)"
# shellcheck disable=SC2086
got="$(tls -tls1_3 -ciphersuites TLS_AES_256_GCM_SHA384 -groups X25519 $CLI)"
[ -z "$got" ] && pass "refuses X25519-only key exchange" || fail "accepted X25519-only key exchange ($got)"
# shellcheck disable=SC2086
got="$(tls -tls1_2 $CLI)"
[ -z "$got" ] && pass "refuses TLS 1.2" || fail "accepted TLS 1.2 ($got)"

# --- 3 and 4. a client in FIPS mode: client certificates and the group --------
# Built as its own module (standard library only), so no module download.
docker run --rm -v "$HERE/tlsclient:/src:ro" -v "$WORK/bin:/out" \
    -e GOFIPS140="$MODULE" -e GOCACHE=/tmp/gocache -e GOPATH=/tmp/gopath \
    --user "$(id -u):$(id -g)" "$GO_IMAGE" sh -c \
    'mkdir /tmp/b && cp /src/main.go /tmp/b/ && cd /tmp/b && go mod init tlsclient >/dev/null 2>&1 &&
     go build -trimpath -o /out/tlsclient . && go version -m /out/tlsclient | grep -q "GOFIPS140=$GOFIPS140"' \
    || die "could not build tests/tlsclient with GOFIPS140=$MODULE"
fipsclient() { # <tlsclient args...>; prints its one line
    docker run --rm --network "$NET" -v "$WORK/bin:/b:ro" -v "$WORK/client:/c:ro" \
        -e GODEBUG=fips140=only "$GO_IMAGE" \
        /b/tlsclient -addr "$TAG-console:9443" -ca /c/ca.pem -server-name "$CONSOLE_DNS" \
        -server-id "$CONSOLE_ID" "$@" 2>&1
}
expect() { # <description> <wanted prefix> <tlsclient args...>
    desc="$1"; want="$2"; shift 2
    line="$(fipsclient "$@")"
    case "$line" in
        "$want"*) pass "$desc: $line" ;;
        *) fail "$desc: got '$line', want '$want...'" ;;
    esac
}
RUNNER="-cert /c/runner.pem -key /c/runner.key"
# shellcheck disable=SC2086
expect "FIPS client offering SecP256r1MLKEM768 then P-256 (onboard-runner)" \
    "ok group=SecP256r1MLKEM768 " $RUNNER -groups SecP256r1MLKEM768,P-256
# shellcheck disable=SC2086
expect "FIPS client with Go's default groups (ends on SecP256r1MLKEM768 after one HelloRetryRequest)" \
    "ok group=SecP256r1MLKEM768 " $RUNNER -groups default
# shellcheck disable=SC2086
expect "FIPS client offering only P-256" "ok group=P-256 " $RUNNER -groups P-256
# shellcheck disable=SC2086
expect "FIPS client offering only P-384" "ok group=P-384 " $RUNNER -groups P-384
# shellcheck disable=SC2086
expect "FIPS client offering only X25519MLKEM768" "refused:" $RUNNER -groups X25519MLKEM768
expect "FIPS client with no client certificate" "refused:" -groups SecP256r1MLKEM768,P-256
expect "FIPS client whose SPIFFE ID is not allowed" "refused:" \
    -cert /c/other.pem -key /c/other.key -groups SecP256r1MLKEM768,P-256

echo
if [ "$FAILS" -eq 0 ]; then
    echo "fips-probe: all checks passed ($IMAGE)"
else
    echo "fips-probe: $FAILS check(s) failed ($IMAGE)"
    exit 1
fi
