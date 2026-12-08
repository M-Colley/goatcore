#!/usr/bin/env bash
# Probe for the oauth2-proxy image built on the Go Cryptographic Module (row 8
# of docs/design/validated-encryption-every-hop.md, probe spec in its
# section 2).
#
# Usage: ops/oauth2-proxy-fips/tests/probe.sh <oauth2-proxy-image>
#
# It proves, against the running container:
#   1. The module. The binary was built with GOFIPS140=v1.0.0-c2097c7c (the
#      snapshot CMVP certificate 5247 covers), and the container's process
#      runs the module in approved mode with every non-approved call refused,
#      GODEBUG=fips140=only (fips140-only.patch; see the Dockerfile).
#   2. The HTTPS listener accepts an approved handshake: TLS 1.3 with
#      TLS_AES_256_GCM_SHA384 over ECDHE P-256 connects, and the server
#      certificate verifies.
#   3. The listener refuses what it must. TLS 1.3 offering only
#      TLS_CHACHA20_POLY1305_SHA256, TLS 1.2 offering only
#      ECDHE-ECDSA-CHACHA20-POLY1305, and key exchange offering only X25519
#      are each refused. A Go TLS server outside approved mode accepts all
#      three, so the refusal is the module enforcing approved mode at runtime.
#   4. The key-exchange group (ADR 1305 decision 7). A TLS client in FIPS
#      mode (ops/ory-fips/tests/tlsgroup, built with GOFIPS140 and run with
#      GODEBUG=fips140=only in the Dockerfile's Go image) connects four times:
#      offering SecP256r1MLKEM768 first, it ends on SecP256r1MLKEM768;
#      offering X25519MLKEM768 first and SecP256r1MLKEM768 second, it ends on
#      SecP256r1MLKEM768, the server's choice; offering X25519MLKEM768 alone,
#      it is refused (server-tls-groups.patch leaves it out); offering P-256
#      only, it ends on P-256.
#   5. Sign-in end to end under `only`, against an OIDC issuer that is itself
#      in FIPS mode (tests/oidcissuer, GODEBUG=fips140=only): /oauth2/start
#      sets the CSRF cookie and sends the browser to the issuer, the callback
#      exchanges the code over TLS and verifies the ID token's RS256
#      signature against the issuer's keys, and the session cookie then
#      authenticates /oauth2/auth and /oauth2/userinfo for that identity. A
#      request without the cookie is refused.
#   6. The deployment's transition. The image the goatnets run today
#      (UPSTREAM_IMAGE, AES-CFB cookies) signs a user in with the same cookie
#      secret; its session cookie, shown to this image, is refused with 401,
#      the answer that sends the user to sign in again, and this image logs
#      no panic.
#
# oauth2-proxy v7.6.0 cannot require a client certificate on its listener;
# the mutual half of the hop into it, and its hop to the upstream, are row 7.
#
# Needs: docker, openssl, curl, python3. Runs on bash 3.2.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
TLSGROUP_SRC="$HERE/../../ory-fips/tests/tlsgroup"

IMAGE="${1:?usage: probe.sh <oauth2-proxy-image>}"
# The image the goatnets run today, as ops/pins/fleet-pins.yaml pins it.
UPSTREAM_IMAGE="${UPSTREAM_IMAGE:-quay.io/oauth2-proxy/oauth2-proxy:v7.6.0@sha256:dcb6ff8dd21bf3058f6a22c6fa385fa5b897a9cd3914c88a2cc2bb0a85f8065d}"
MODULE="v1.0.0-c2097c7c"
# The FIPS client and issuer are built in the same Go image as oauth2-proxy.
GO_IMAGE="${GO_IMAGE:-$(sed -n 's/^FROM \(golang:[^ ]*\) AS gobuild$/\1/p' "$HERE/../Dockerfile")}"
[ -n "$GO_IMAGE" ] || { echo "FATAL no gobuild image in $HERE/../Dockerfile"; exit 1; }

OP="${OAUTH2_PROXY_PORT:-24680}"
OP_PREV="${OAUTH2_PROXY_PREV_PORT:-24681}"
IP="${ISSUER_PORT:-24682}"
EMAIL="probe@example.org"
CLIENT_ID="oauth2-proxy-probe"

TAG="oauth2-proxy-fips-probe-$$"
WORK="$(mktemp -d)"
NET="$TAG"
FAILS=0

pass() { printf 'PASS  %s\n' "$*"; }
fail() { printf 'FAIL  %s\n' "$*"; FAILS=$((FAILS + 1)); }
die() { printf 'FATAL %s\n' "$*"; exit 1; }

cleanup() {
    rc=$?
    if [ "$rc" -ne 0 ] || [ "$FAILS" -ne 0 ]; then
        for c in oauth2-proxy issuer; do
            echo "--- last log lines: $c"
            docker logs --tail 40 "$TAG-$c" 2>&1 || true
        done
    fi
    docker rm -f "$TAG-oauth2-proxy" "$TAG-prev" "$TAG-issuer" >/dev/null 2>&1 || true
    docker network rm "$NET" >/dev/null 2>&1 || true
    rm -rf "$WORK"
}
trap cleanup EXIT

# --- certificates: a throwaway CA and two ec-p256 server certificates -------
cd "$WORK"
mkdir -p etc bin
openssl ecparam -name prime256v1 -genkey -noout -out ca.key 2>/dev/null
openssl req -x509 -new -key ca.key -sha256 -days 1 -subj "/CN=oauth2-proxy-fips-probe CA" -out etc/ca.pem 2>/dev/null
leaf() { # <name> <subjectAltName>
    openssl ecparam -name prime256v1 -genkey -noout -out "etc/$1.key" 2>/dev/null
    openssl req -new -key "etc/$1.key" -subj "/CN=$1" -out "$1.csr" 2>/dev/null
    printf 'subjectAltName=%s\nextendedKeyUsage=serverAuth\n' "$2" > "$1.ext"
    openssl x509 -req -in "$1.csr" -CA etc/ca.pem -CAkey ca.key -CAcreateserial -days 1 -sha256 \
        -extfile "$1.ext" -out "etc/$1.crt" 2>/dev/null
}
leaf oauth2-proxy "DNS:oauth2-proxy,IP:127.0.0.1"
leaf issuer "DNS:issuer"
# oauth2-proxy sends the file's bytes as they are, a trailing newline included.
openssl rand -hex 24 | tr -d '\n' > etc/client-secret
# The images run as non-root users; the files are throwaway.
chmod 0644 etc/*

# --- the FIPS client and the issuer, built once in the Go image -------------
docker run --rm --user "$(id -u):$(id -g)" \
    -v "$TLSGROUP_SRC:/src/tlsgroup:ro" -v "$HERE/oidcissuer:/src/oidcissuer:ro" -v "$WORK/bin:/out" \
    -e HOME=/tmp -e GOCACHE=/tmp/gocache -e GOFIPS140="$MODULE" -e GOTOOLCHAIN=local -e CGO_ENABLED=0 \
    "$GO_IMAGE" sh -c '
        set -e
        for p in tlsgroup oidcissuer; do
            go build -trimpath -o "/out/$p" "/src/$p/main.go"
            go version -m "/out/$p" | grep -q "GOFIPS140=$GOFIPS140"
        done' || die "could not build the FIPS client and issuer with GOFIPS140=$MODULE"

docker network create "$NET" >/dev/null

docker run -d --name "$TAG-issuer" --network "$NET" --network-alias issuer \
    -p "127.0.0.1:${IP}:${IP}" -v "$WORK:/w:ro" -e GODEBUG=fips140=only \
    "$GO_IMAGE" /w/bin/oidcissuer -addr ":${IP}" -issuer "https://issuer:${IP}" \
    -cert /w/etc/issuer.crt -key /w/etc/issuer.key \
    -client-id "$CLIENT_ID" -client-secret-file /w/etc/client-secret -email "$EMAIL" >/dev/null

C=(curl -sS --max-time 15 --cacert "$WORK/etc/ca.pem"
   --resolve "oauth2-proxy:${OP}:127.0.0.1" --resolve "oauth2-proxy:${OP_PREV}:127.0.0.1"
   --resolve "issuer:${IP}:127.0.0.1")
ready() { # <url>
    [ "$("${C[@]}" -o /dev/null -w '%{http_code}' "$1" 2>/dev/null)" = "200" ]
}
# oauth2-proxy reads the issuer's discovery document at start, so the issuer
# answers first.
i=0
until ready "https://issuer:${IP}/.well-known/openid-configuration"; do
    i=$((i + 1)); [ "$i" -lt 60 ] || die "the issuer did not become ready over TLS"; sleep 1
done

# Both containers take one cookie secret, as a deployment keeps its secret
# across an image change.
OAUTH2_PROXY_COOKIE_SECRET="$(openssl rand -hex 16)"
export OAUTH2_PROXY_COOKIE_SECRET
o2p_run() { # <container> <network alias> <host port> <image>
    name="$1"; alias="$2"; port="$3"; image="$4"
    docker run -d --name "$name" --network "$NET" \
        --network-alias "$alias" -p "127.0.0.1:${port}:8443" -v "$WORK/etc:/etc/probe:ro" \
        -e OAUTH2_PROXY_COOKIE_SECRET "$image" \
        --http-address=- --https-address=:8443 \
        --tls-cert-file=/etc/probe/oauth2-proxy.crt --tls-key-file=/etc/probe/oauth2-proxy.key \
        --provider=oidc --oidc-issuer-url="https://issuer:${IP}" --provider-ca-file=/etc/probe/ca.pem \
        --client-id="$CLIENT_ID" --client-secret-file=/etc/probe/client-secret \
        --redirect-url="https://oauth2-proxy:${port}/oauth2/callback" \
        --email-domain='*' --upstream=static://200 --code-challenge-method=S256 >/dev/null
}
o2p_run "$TAG-oauth2-proxy" oauth2-proxy "$OP" "$IMAGE"
i=0
until ready "https://oauth2-proxy:${OP}/ping"; do
    i=$((i + 1)); [ "$i" -lt 60 ] || die "oauth2-proxy did not become ready over TLS"; sleep 1
done
pass "oauth2-proxy and the issuer ready over TLS"

# --- 1. the module ----------------------------------------------------------
bin="$WORK/oauth2-proxy.bin"
docker cp -q "$TAG-oauth2-proxy:/bin/oauth2-proxy" "$bin"
if grep -a -q -F "$(printf '\tGOFIPS140=%s' "$MODULE")" "$bin"; then
    pass "oauth2-proxy binary built with GOFIPS140=$MODULE"
else
    fail "oauth2-proxy binary does not carry GOFIPS140=$MODULE"
fi
rm -f "$bin"
# The image has no shell to read /proc/1/environ; the container's configured
# environment is the one its entrypoint process starts with.
if docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$TAG-oauth2-proxy" | grep -qx 'GODEBUG=fips140=only'; then
    pass "oauth2-proxy process runs with GODEBUG=fips140=only"
else
    fail "oauth2-proxy process does not run with GODEBUG=fips140=only"
fi

# --- 2 and 3. the HTTPS listener --------------------------------------------
tls() { # <openssl s_client args...>; prints the negotiated cipher or nothing
    out="$(openssl s_client -connect "127.0.0.1:${OP}" -servername oauth2-proxy \
        -CAfile "$WORK/etc/ca.pem" -verify_return_error "$@" </dev/null 2>&1 || true)"
    if printf '%s\n' "$out" | grep -q 'Verify return code: 0 (ok)'; then
        printf '%s\n' "$out" | sed -n 's/.*Cipher is \([A-Z0-9_-]*\).*/\1/p' | grep -v '^0000$' | head -1
    fi
}
got="$(tls -tls1_3 -ciphersuites TLS_AES_256_GCM_SHA384 -groups P-256)"
[ "$got" = "TLS_AES_256_GCM_SHA384" ] \
    && pass "listener accepts TLS 1.3 AES-256-GCM over P-256, certificate verified" \
    || fail "listener did not complete TLS 1.3 AES-256-GCM over P-256 (got '${got}')"
got="$(tls -tls1_3 -ciphersuites TLS_CHACHA20_POLY1305_SHA256 -groups P-256)"
[ -z "$got" ] && pass "listener refuses TLS 1.3 ChaCha20-Poly1305" \
    || fail "listener accepted TLS 1.3 ChaCha20-Poly1305 ($got)"
got="$(tls -tls1_2 -cipher ECDHE-ECDSA-CHACHA20-POLY1305)"
[ -z "$got" ] && pass "listener refuses TLS 1.2 ChaCha20-Poly1305" \
    || fail "listener accepted TLS 1.2 ChaCha20-Poly1305 ($got)"
got="$(tls -tls1_3 -ciphersuites TLS_AES_256_GCM_SHA384 -groups X25519)"
[ -z "$got" ] && pass "listener refuses X25519-only key exchange" \
    || fail "listener accepted X25519-only key exchange ($got)"

# --- 4. the key-exchange group ----------------------------------------------
GROUPS_OUT=""
for offer in SecP256r1MLKEM768,CurveP256 X25519MLKEM768,SecP256r1MLKEM768,CurveP256 X25519MLKEM768 CurveP256; do
    line="$(docker run --rm --network "$NET" -v "$WORK:/w:ro" -e GODEBUG=fips140=only "$GO_IMAGE" \
        /w/bin/tlsgroup -ca /w/etc/ca.pem -groups "$offer" listener=oauth2-proxy:8443 2>&1 || true)"
    GROUPS_OUT="$GROUPS_OUT$offer $line
"
done
group_of() { # <offer>
    printf '%s' "$GROUPS_OUT" | awk -v o="$1" '$1 == o && $2 == "listener" { $1 = ""; $2 = ""; sub(/^  /, ""); print; exit }'
}
got="$(group_of SecP256r1MLKEM768,CurveP256)"
[ "$got" = "SecP256r1MLKEM768" ] \
    && pass "listener negotiates SecP256r1MLKEM768 with a FIPS client offering it first" \
    || fail "listener with a FIPS client offering SecP256r1MLKEM768 first ended on '${got}'"
got="$(group_of X25519MLKEM768,SecP256r1MLKEM768,CurveP256)"
[ "$got" = "SecP256r1MLKEM768" ] \
    && pass "listener picks SecP256r1MLKEM768 when a FIPS client offers X25519MLKEM768 first" \
    || fail "listener with a FIPS client offering X25519MLKEM768 then SecP256r1MLKEM768 ended on '${got}'"
got="$(group_of X25519MLKEM768)"
case "$got" in
    error*) pass "listener refuses a FIPS client offering X25519MLKEM768 alone" ;;
    *) fail "listener with a FIPS client offering X25519MLKEM768 alone ended on '${got}'" ;;
esac
got="$(group_of CurveP256)"
[ "$got" = "CurveP256" ] \
    && pass "listener still accepts a FIPS client offering P-256 only" \
    || fail "listener with a FIPS client offering P-256 only ended on '${got}'"
if [ "$FAILS" -ne 0 ]; then
    echo "--- FIPS client output"
    printf '%s' "$GROUPS_OUT"
fi

# --- 5. sign-in end to end --------------------------------------------------
location() { sed -n 's/^[Ll]ocation: *//p' | tr -d '\r' | head -1; }
JAR="$WORK/jar"
O="https://oauth2-proxy:${OP}"

code="$("${C[@]}" -o /dev/null -w '%{http_code}' "$O/oauth2/auth" || true)"
[ "$code" = "401" ] && pass "a request without a session is refused (401)" \
    || fail "a request without a session got $code, want 401"

to_issuer="$("${C[@]}" -c "$JAR" -b "$JAR" -o /dev/null -D - "$O/oauth2/start?rd=%2F" | location)" || true
case "$to_issuer" in
    "https://issuer:${IP}/authorize?"*code_challenge_method=S256*)
        pass "/oauth2/start set the CSRF cookie and sent the browser to the issuer, with an S256 code challenge" ;;
    *) fail "/oauth2/start did not redirect to the issuer's authorize endpoint (got '${to_issuer}')" ;;
esac

callback="$("${C[@]}" -o /dev/null -D - "$to_issuer" | location)" || true
case "$callback" in
    "$O/oauth2/callback?"*) ;;
    *) fail "the issuer did not redirect to the callback (got '${callback}')" ;;
esac

after="$("${C[@]}" -c "$JAR" -b "$JAR" -o /dev/null -D - "$callback" | location)" || true
[ "$after" = "/" ] && pass "the callback exchanged the code over TLS, verified the ID token and redirected to /" \
    || fail "the callback did not complete sign-in (redirected to '${after}')"

code="$("${C[@]}" -b "$JAR" -o /dev/null -w '%{http_code}' "$O/oauth2/auth" || true)"
[ "$code" = "202" ] && pass "the session cookie authenticates /oauth2/auth (202)" \
    || fail "/oauth2/auth with the session cookie got $code, want 202"

email="$("${C[@]}" -b "$JAR" "$O/oauth2/userinfo" | python3 -I -c 'import json,sys; print(json.load(sys.stdin).get("email",""))' 2>/dev/null || true)"
[ "$email" = "$EMAIL" ] && pass "/oauth2/userinfo names the signed-in identity ($EMAIL)" \
    || fail "/oauth2/userinfo named '${email}', want $EMAIL"

# --- 6. the deployment's transition ---------------------------------------
sign_in() { # <base url> <cookie jar>; prints where the callback redirected
    to="$("${C[@]}" -c "$2" -b "$2" -o /dev/null -D - "$1/oauth2/start?rd=%2F" | location)" || true
    cb="$("${C[@]}" -o /dev/null -D - "$to" | location)" || true
    "${C[@]}" -c "$2" -b "$2" -o /dev/null -D - "$cb" | location || true
}
o2p_run "$TAG-prev" oauth2-proxy-prev "$OP_PREV" "$UPSTREAM_IMAGE"
P="https://oauth2-proxy:${OP_PREV}"
i=0
until ready "$P/ping"; do
    i=$((i + 1)); [ "$i" -lt 60 ] || die "the upstream image did not become ready over TLS"; sleep 1
done
JAR_PREV="$WORK/jar-prev"
after="$(sign_in "$P" "$JAR_PREV")"
code="$("${C[@]}" -b "$JAR_PREV" -o /dev/null -w '%{http_code}' "$P/oauth2/auth" || true)"
if [ "$after" = "/" ] && [ "$code" = "202" ]; then
    # The jar holds the cookie by host name alone, so it is sent to this
    # image's port as it is.
    code="$("${C[@]}" -b "$JAR_PREV" -o /dev/null -w '%{http_code}' "$O/oauth2/auth" || true)"
    [ "$code" = "401" ] \
        && pass "a session cookie from the upstream image (AES-CFB) is refused with 401, so its holder signs in again" \
        || fail "a session cookie from the upstream image got $code, want 401"
else
    fail "the upstream image did not sign in (callback to '${after}', /oauth2/auth $code)"
fi
if docker logs "$TAG-oauth2-proxy" 2>&1 | grep -q 'panic'; then
    fail "oauth2-proxy logged a panic"
    docker logs "$TAG-oauth2-proxy" 2>&1 | grep -A8 'panic' | head -20
else
    pass "oauth2-proxy logged no panic over the run"
fi

if [ "$FAILS" -ne 0 ]; then
    echo "RESULT  $FAILS check(s) failed"
    exit 1
fi
echo "RESULT  every check passed"
