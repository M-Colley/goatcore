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
#   7. Mutual TLS to the upstream (upstream-mtls.patch; ADR 1302 decisions 2
#      and 4, ADR 1305 decision 1). An upstream in FIPS mode standing in for
#      door-admit (tests/mtlsupstream, GODEBUG=fips140=only) requires a client
#      certificate from a SPIFFE trust bundle that is not the web CA. Through
#      this image, signed in: the upstream sees TLS 1.3, SecP256r1MLKEM768, and
#      the client SPIFFE ID; the client offered SecP256r1MLKEM768 first and
#      neither X25519MLKEM768 nor X25519; a WebSocket upgrade takes the same
#      path; an upstream with another SPIFFE ID, and one whose certificate is
#      from another CA, are refused (502); a client SVID rewritten in place is
#      presented on the next request; and the image refuses to start with only
#      some of the four options.
#   8. Mutual TLS on the listener (listener-mtls.patch; row 7, ADR 1305
#      decision 1). The image serves its HTTPS listener with its own SVID and
#      the two client options, the SPIFFE IDs given as one comma-separated
#      environment value. A FIPS client standing in for Traefik's SPIFFE
#      serversTransport (tests/listenerclient, GODEBUG=fips140=only) is
#      admitted with either listed ID and ends on SecP256r1MLKEM768 from
#      Traefik's offer (X25519MLKEM768 first). Refused: TLS 1.3 and TLS 1.2
#      ChaCha20, TLS 1.2 with an approved suite, X25519 alone, X25519MLKEM768
#      alone, no client certificate, another SPIFFE ID, a certificate from
#      another CA, a listed ID with a second URI SAN, a certificate for server
#      authentication only. A listener SVID rewritten in place is served on the next
#      handshake. The HTTP listener answers beside it, and is off with
#      --http-address=-. The image refuses to start with one of the two
#      options alone.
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
OP_MTLS="${OAUTH2_PROXY_MTLS_PORT:-24683}"
OP_LIS="${OAUTH2_PROXY_LISTENER_PORT:-24684}"
OP_LIS_PLAIN="${OAUTH2_PROXY_LISTENER_PLAIN_PORT:-24685}"
OP_LIS_ONLY_PLAIN="${OAUTH2_PROXY_LISTENER_ONLY_PLAIN_PORT:-24686}"
TD="example.org"
CLIENT_SPIFFE_ID="spiffe://$TD/oauth2-proxy-ext-probe"
UPSTREAM_SPIFFE_ID="spiffe://$TD/door-admit-probe"
LISTENER_SPIFFE_ID="spiffe://$TD/oauth2-proxy-probe"
FRONT_ID="spiffe://$TD/traefik"
FRONT_ID_B="spiffe://$TD/traefik-b"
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
        for c in oauth2-proxy issuer mtls door-admit listener listener-only; do
            echo "--- last log lines: $c"
            docker logs --tail 40 "$TAG-$c" 2>&1 || true
        done
    fi
    docker rm -f "$TAG-oauth2-proxy" "$TAG-prev" "$TAG-issuer" "$TAG-mtls" "$TAG-door-admit" \
        "$TAG-listener" "$TAG-listener-only" >/dev/null 2>&1 || true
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
# SPIFFE certificates (section 7) from their own CA, as SPIRE's bundle is not
# the web CA, and one more CA the upstream must not be accepted from.
mkdir -p svid
svid_ca() { # <name>
    openssl ecparam -name prime256v1 -genkey -noout -out "$1.key" 2>/dev/null
    openssl req -x509 -new -key "$1.key" -sha256 -days 1 -subj "/O=$1" -out "$1.pem" 2>/dev/null
}
svid() { # <ca> <spiffe id> <serial> <out prefix> [<more SANs> [<extended key usage>]]
    openssl ecparam -name prime256v1 -genkey -noout -out "$4_key.pem" 2>/dev/null
    openssl req -new -key "$4_key.pem" -subj "/O=SPIRE" -out "$4.csr" 2>/dev/null
    printf 'subjectAltName=URI:%s%s\nextendedKeyUsage=%s\nkeyUsage=digitalSignature\n' \
        "$2" "${5:+,$5}" "${6:-serverAuth,clientAuth}" > "$4.ext"
    openssl x509 -req -in "$4.csr" -CA "$1.pem" -CAkey "$1.key" -set_serial "$3" -days 1 -sha256 \
        -extfile "$4.ext" -out "$4.pem" 2>/dev/null
    rm -f "$4.csr" "$4.ext"
}
svid_ca spiffe-ca
svid_ca other-ca
cp spiffe-ca.pem svid/bundle.pem
svid spiffe-ca "$CLIENT_SPIFFE_ID" 1 svid/svid
svid spiffe-ca "$UPSTREAM_SPIFFE_ID" 100 etc/door-admit
svid spiffe-ca "spiffe://$TD/someone-else" 101 etc/someone-else
svid other-ca "$UPSTREAM_SPIFFE_ID" 102 etc/other-ca-door-admit
# Section 8: the listener's SVID and the front door's client certificates.
svid spiffe-ca "$LISTENER_SPIFFE_ID" 200 svid/listener
svid spiffe-ca "$FRONT_ID" 300 etc/front
svid spiffe-ca "$FRONT_ID_B" 301 etc/front-b
svid spiffe-ca "spiffe://$TD/someone-else" 302 etc/front-someone-else
svid other-ca "$FRONT_ID" 303 etc/front-other-ca
# A listed ID first and a second URI SAN after it; an SVID carries one.
svid spiffe-ca "$FRONT_ID" 304 etc/front-two-uris "URI:spiffe://$TD/someone-else"
svid spiffe-ca "$FRONT_ID" 305 etc/front-server-auth "" serverAuth
cp spiffe-ca.pem etc/spiffe-ca.pem
# oauth2-proxy sends the file's bytes as they are, a trailing newline included.
openssl rand -hex 24 | tr -d '\n' > etc/client-secret
# The images run as non-root users; the files are throwaway.
chmod 0644 etc/* svid/*

# --- the FIPS client and the issuer, built once in the Go image -------------
docker run --rm --user "$(id -u):$(id -g)" \
    -v "$TLSGROUP_SRC:/src/tlsgroup:ro" -v "$HERE/oidcissuer:/src/oidcissuer:ro" \
    -v "$HERE/mtlsupstream:/src/mtlsupstream:ro" -v "$HERE/listenerclient:/src/listenerclient:ro" -v "$WORK/bin:/out" \
    -e HOME=/tmp -e GOCACHE=/tmp/gocache -e GOFIPS140="$MODULE" -e GOTOOLCHAIN=local -e CGO_ENABLED=0 \
    "$GO_IMAGE" sh -c '
        set -e
        for p in tlsgroup oidcissuer mtlsupstream listenerclient; do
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
   --resolve "oauth2-proxy:${OP_MTLS}:127.0.0.1" --resolve "issuer:${IP}:127.0.0.1")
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
o2p_run() { # <container> <network alias> <host port> <image> [<upstream> <flag>...]
    name="$1"; alias="$2"; port="$3"; image="$4"; upstream="${5:-static://200}"
    shift 4; [ $# -eq 0 ] || shift
    docker run -d --name "$name" --network "$NET" \
        --network-alias "$alias" -p "127.0.0.1:${port}:8443" -v "$WORK/etc:/etc/probe:ro" \
        -v "$WORK/svid:/run/spiffe:ro" \
        -e OAUTH2_PROXY_COOKIE_SECRET "$image" \
        --http-address=- --https-address=:8443 \
        --tls-cert-file=/etc/probe/oauth2-proxy.crt --tls-key-file=/etc/probe/oauth2-proxy.key \
        --provider=oidc --oidc-issuer-url="https://issuer:${IP}" --provider-ca-file=/etc/probe/ca.pem \
        --client-id="$CLIENT_ID" --client-secret-file=/etc/probe/client-secret \
        --redirect-url="https://oauth2-proxy:${port}/oauth2/callback" \
        --email-domain='*' --upstream="$upstream" --code-challenge-method=S256 ${1+"$@"} >/dev/null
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
# --- 7. mutual TLS to the upstream -----------------------------------------
docker run -d --name "$TAG-door-admit" --network "$NET" --network-alias door-admit \
    -v "$WORK:/w:ro" -e GODEBUG=fips140=only "$GO_IMAGE" \
    /w/bin/mtlsupstream -client-ca /w/etc/spiffe-ca.pem \
    -listen ":9001,/w/etc/door-admit.pem,/w/etc/door-admit_key.pem" \
    -listen ":9002,/w/etc/someone-else.pem,/w/etc/someone-else_key.pem" \
    -listen ":9003,/w/etc/other-ca-door-admit.pem,/w/etc/other-ca-door-admit_key.pem" >/dev/null
MTLS_FLAGS=(--upstream-tls-cert-file=/run/spiffe/svid.pem --upstream-tls-key-file=/run/spiffe/svid_key.pem
            --upstream-ca-file=/run/spiffe/bundle.pem --upstream-spiffe-id="$UPSTREAM_SPIFFE_ID")
# One upstream per listener, routed by path; the four options apply to all three.
o2p_run "$TAG-mtls" oauth2-proxy-mtls "$OP_MTLS" "$IMAGE" "https://door-admit:9001/" \
    --upstream="https://door-admit:9002/someone-else/" --upstream="https://door-admit:9003/other-ca/" \
    "${MTLS_FLAGS[@]}" || true
M="https://oauth2-proxy:${OP_MTLS}"
mtls_up=1
i=0
until ready "$M/ping"; do
    i=$((i + 1)); [ "$i" -lt 30 ] || { mtls_up=0; break; }; sleep 1
done
# The session cookie from section 5 is held by host name, so it is sent here.
upstream_says() { # <path>; prints the upstream's JSON answer, or nothing
    "${C[@]}" -b "$JAR" "$M$1" 2>/dev/null || true
}
field() { # <name>; reads the upstream's JSON answer on stdin
    python3 -I -c '
import json, sys
try:
    v = json.load(sys.stdin).get(sys.argv[1], "")
except Exception:
    sys.exit(0)
print(",".join(v) if isinstance(v, list) else v)' "$1"
}
if [ "$mtls_up" = 1 ]; then
    body="$(upstream_says /)"
    ver="$(printf '%s' "$body" | field version)"
    grp="$(printf '%s' "$body" | field group)"
    cli="$(printf '%s' "$body" | field client)"
    off="$(printf '%s' "$body" | field offered)"
    ser1="$(printf '%s' "$body" | field serial)"
    if [ "$ver" = "TLS 1.3" ] && [ "$grp" = "SecP256r1MLKEM768" ] && [ "$cli" = "$CLIENT_SPIFFE_ID" ]; then
        pass "the upstream sees TLS 1.3, SecP256r1MLKEM768 and the client SPIFFE ID $CLIENT_SPIFFE_ID"
    else
        fail "the upstream saw version '${ver}', group '${grp}', client '${cli}' (answer: $(printf '%s' "$body" | head -c 200))"
    fi
    case "$off" in
        *X25519*) fail "the client offered X25519 or X25519MLKEM768 ($off)" ;;
        SecP256r1MLKEM768|SecP256r1MLKEM768,*) pass "the client offered SecP256r1MLKEM768 first, and neither X25519MLKEM768 nor X25519 ($off)" ;;
        *) fail "the client offered '${off}', want SecP256r1MLKEM768 first" ;;
    esac
    hdrs="$("${C[@]}" -b "$JAR" --http1.1 --max-time 5 -o /dev/null -D - \
        -H 'Connection: Upgrade' -H 'Upgrade: websocket' -H 'Sec-WebSocket-Version: 13' \
        -H 'Sec-WebSocket-Key: b2F1dGgyLXByb3h5LXByb2Jl' "$M/ws" 2>/dev/null | tr -d '\r' || true)"
    if printf '%s\n' "$hdrs" | grep -q '^HTTP/1.1 101' \
        && printf '%s\n' "$hdrs" | grep -qix 'x-probe-group: SecP256r1MLKEM768' \
        && printf '%s\n' "$hdrs" | grep -qix "x-probe-client: $CLIENT_SPIFFE_ID"; then
        pass "a WebSocket upgrade reaches the upstream over the same mutual TLS"
    else
        fail "a WebSocket upgrade did not reach the upstream over mutual TLS (headers: $(printf '%s' "$hdrs" | tr '\n' ' ' | head -c 200))"
    fi
    code="$("${C[@]}" -b "$JAR" -o /dev/null -w '%{http_code}' "$M/someone-else/" || true)"
    [ "$code" = "502" ] && pass "an upstream with another SPIFFE ID is refused (502)" \
        || fail "an upstream with another SPIFFE ID got $code, want 502"
    code="$("${C[@]}" -b "$JAR" -o /dev/null -w '%{http_code}' "$M/other-ca/" || true)"
    [ "$code" = "502" ] && pass "an upstream whose certificate is from another CA is refused (502)" \
        || fail "an upstream whose certificate is from another CA got $code, want 502"
    # Rewrite the client SVID in place, as the SPIRE helper does on rotation.
    (cd "$WORK" && svid spiffe-ca "$CLIENT_SPIFFE_ID" 2 svid/next && chmod 0644 svid/next.pem svid/next_key.pem \
        && mv svid/next_key.pem svid/svid_key.pem && mv svid/next.pem svid/svid.pem)
    ser2=""
    i=0
    while [ "$i" -lt 10 ]; do
        ser2="$(upstream_says / | field serial)"
        [ "$ser2" = "2" ] && break
        i=$((i + 1)); sleep 1
    done
    [ "$ser1" = "1" ] && [ "$ser2" = "2" ] \
        && pass "a client SVID rewritten in place is presented on the next request, without a restart" \
        || fail "after rewriting the client SVID the upstream saw serial '${ser2}' (before: '${ser1}'), want 2 after 1"
else
    fail "the image did not start with the four mutual-TLS upstream options"
fi
# Validation: only one of the four options set.
out="$(timeout 60 docker run --rm --network "$NET" -v "$WORK/etc:/etc/probe:ro" -e OAUTH2_PROXY_COOKIE_SECRET "$IMAGE" \
    --http-address=:4180 --provider=oidc --oidc-issuer-url="https://issuer:${IP}" --provider-ca-file=/etc/probe/ca.pem \
    --client-id="$CLIENT_ID" --client-secret-file=/etc/probe/client-secret --email-domain='*' \
    --upstream="https://door-admit:9001/" --upstream-spiffe-id="$UPSTREAM_SPIFFE_ID" 2>&1)" && rc=0 || rc=$?
if [ "$rc" -ne 0 ] && printf '%s\n' "$out" | grep -q 'set together or not at all'; then
    pass "the image refuses to start with only some of the four mutual-TLS options"
else
    fail "with only --upstream-spiffe-id the image exited $rc without naming the missing options ($(printf '%s' "$out" | tail -3 | tr '\n' ' ' | head -c 200))"
fi

# --- 8. mutual TLS on the listener -----------------------------------------
LIS_FLAGS=(--provider=oidc --oidc-issuer-url="https://issuer:${IP}" --provider-ca-file=/etc/probe/ca.pem
           --client-id="$CLIENT_ID" --client-secret-file=/etc/probe/client-secret
           --redirect-url="https://oauth2-proxy-listener/oauth2/callback" --email-domain='*' --upstream=static://200
           --https-address=0.0.0.0:8443 --tls-cert-file=/run/spiffe/listener.pem
           --tls-key-file=/run/spiffe/listener_key.pem --tls-client-ca-file=/run/spiffe/bundle.pem)
lis_run() { # <container> <alias> <plain host port> <--http-address value> [<TLS host port>]
    tls_port=()
    [ -n "${5:-}" ] && tls_port=(-p "127.0.0.1:${5}:8443")
    docker run -d --name "$1" --network "$NET" --network-alias "$2" \
        -p "127.0.0.1:${3}:4180" ${tls_port[@]+"${tls_port[@]}"} -v "$WORK/etc:/etc/probe:ro" -v "$WORK/svid:/run/spiffe:ro" \
        -e OAUTH2_PROXY_COOKIE_SECRET -e OAUTH2_PROXY_TLS_CLIENT_SPIFFE_IDS="$FRONT_ID,$FRONT_ID_B" \
        "$IMAGE" --http-address="$4" "${LIS_FLAGS[@]}" >/dev/null
}
front() { # <alias> <groups> [<listenerclient flags>...]; prints the client's one line
    a="$1"; g="$2"; shift 2
    docker run --rm --network "$NET" -v "$WORK:/w:ro" -e GODEBUG=fips140=only "$GO_IMAGE" \
        /w/bin/listenerclient -bundle /w/svid/bundle.pem -server-id "$LISTENER_SPIFFE_ID" -groups "$g" \
        ${1+"$@"} "$a:8443" 2>&1 | tail -1 || true
}
FRONT_CERT=(-cert /w/etc/front.pem -key /w/etc/front_key.pem)
TRAEFIK_OFFER="X25519MLKEM768,SecP256r1MLKEM768,X25519,CurveP256"
lis_run "$TAG-listener" oauth2-proxy-listener "$OP_LIS_PLAIN" 0.0.0.0:4180 "$OP_LIS"
lis_up=0
i=0
while [ "$i" -lt 30 ]; do
    case "$(front oauth2-proxy-listener "$TRAEFIK_OFFER" "${FRONT_CERT[@]}")" in ok*) lis_up=1; break ;; esac
    i=$((i + 1)); sleep 1
done
if [ "$lis_up" = 1 ]; then
    out="$(front oauth2-proxy-listener "$TRAEFIK_OFFER" "${FRONT_CERT[@]}")"
    case "$out" in
        "ok version=TLS 1.3 group=SecP256r1MLKEM768 serial=200 status=200")
            pass "approved: $FRONT_ID admitted on TLS 1.3, listener SVID $LISTENER_SPIFFE_ID verified, /ping 200 ($out)" ;;
        *) fail "approved: $FRONT_ID was not admitted as expected ($out)" ;;
    esac
    out="$(front oauth2-proxy-listener "$TRAEFIK_OFFER" -cert /w/etc/front-b.pem -key /w/etc/front-b_key.pem)"
    case "$out" in
        ok*status=200) pass "approved: the second ID of the comma-separated environment list, $FRONT_ID_B, admitted ($out)" ;;
        *) fail "approved: $FRONT_ID_B from the environment list was not admitted ($out)" ;;
    esac
    ltls() { # <openssl s_client args...>; prints s_client's output
        timeout 15 openssl s_client -connect "127.0.0.1:${OP_LIS}" -CAfile "$WORK/svid/bundle.pem" -verify_return_error \
            "$@" </dev/null 2>&1 || true
    }
    alert_of() { sed -n 's/.*SSL alert number \([0-9]*\).*/\1/p' | head -1; }
    FRONT_PEM=(-cert "$WORK/etc/front.pem" -key "$WORK/etc/front_key.pem")
    out="$(ltls "${FRONT_PEM[@]}" -tls1_3 -ciphersuites TLS_AES_256_GCM_SHA384 -groups P-256)"
    if printf '%s\n' "$out" | grep -q 'Verify return code: 0 (ok)' \
        && printf '%s\n' "$out" | grep -q 'Cipher is TLS_AES_256_GCM_SHA384' \
        && ! printf '%s\n' "$out" | grep -q 'alert'; then
        pass "approved: TLS 1.3 TLS_AES_256_GCM_SHA384 over P-256 with the client certificate, listener certificate verified (openssl)"
    else
        fail "approved: openssl TLS 1.3 AES-256-GCM over P-256 with the client certificate did not complete ($(printf '%s' "$out" | grep -E 'alert|error|Cipher' | head -2 | tr '\n' ' '))"
    fi
    refused_tls() { # <what> <openssl args...>
        what="$1"; shift
        out="$(ltls "${FRONT_PEM[@]}" "$@")"
        alert="$(printf '%s\n' "$out" | alert_of)"
        # A refusal is a TLS alert on a connection that was made; a refused
        # or failed connect is a failure of the probe, not a refusal.
        if printf '%s\n' "$out" | grep -q '^CONNECTED(' && [ -n "$alert" ]; then
            pass "refused: $what (alert $alert)"
        else
            fail "refused: $what was not refused with a TLS alert ($(printf '%s' "$out" | grep -E 'Cipher is|error' | head -2 | tr '\n' ' '))"
        fi
    }
    refused_tls "TLS 1.3 ChaCha20-Poly1305 only" -tls1_3 -ciphersuites TLS_CHACHA20_POLY1305_SHA256 -groups P-256
    refused_tls "TLS 1.2 ChaCha20-Poly1305 only" -tls1_2 -cipher ECDHE-ECDSA-CHACHA20-POLY1305
    refused_tls "X25519 only" -tls1_3 -ciphersuites TLS_AES_256_GCM_SHA384 -groups X25519
    out="$(front oauth2-proxy-listener CurveP256 "${FRONT_CERT[@]}" -tls12)"
    case "$out" in
        error*) pass "refused: TLS 1.2 with an approved suite, from the FIPS client ($out)" ;;
        *) fail "refused: TLS 1.2 was accepted ($out)" ;;
    esac
    # TLS 1.3 refuses a missing client certificate after the client's last
    # handshake message; -ign_eof keeps s_client reading until the alert.
    out="$(ltls -tls1_3 -ciphersuites TLS_AES_256_GCM_SHA384 -groups P-256 -ign_eof)"
    if printf '%s\n' "$out" | grep -q 'alert number 116\|certificate required'; then
        pass "refused: no client certificate (alert $(printf '%s\n' "$out" | alert_of), certificate required)"
    else
        fail "refused: a handshake without a client certificate was not refused with certificate required ($(printf '%s' "$out" | grep -E 'alert|error' | head -2 | tr '\n' ' '))"
    fi
    out="$(front oauth2-proxy-listener "$TRAEFIK_OFFER" -cert /w/etc/front-someone-else.pem -key /w/etc/front-someone-else_key.pem)"
    case "$out" in
        error*) pass "refused: a client certificate with another SPIFFE ID ($out)" ;;
        *) fail "refused: a client certificate with another SPIFFE ID was admitted ($out)" ;;
    esac
    out="$(front oauth2-proxy-listener "$TRAEFIK_OFFER" -cert /w/etc/front-other-ca.pem -key /w/etc/front-other-ca_key.pem)"
    case "$out" in
        error*) pass "refused: a client certificate from another CA ($out)" ;;
        *) fail "refused: a client certificate from another CA was admitted ($out)" ;;
    esac
    out="$(front oauth2-proxy-listener "$TRAEFIK_OFFER" -cert /w/etc/front-two-uris.pem -key /w/etc/front-two-uris_key.pem)"
    case "$out" in
        error*) pass "refused: a client certificate with a listed SPIFFE ID and a second URI SAN ($out)" ;;
        *) fail "refused: a client certificate with two URI SANs was admitted ($out)" ;;
    esac
    out="$(front oauth2-proxy-listener "$TRAEFIK_OFFER" -cert /w/etc/front-server-auth.pem -key /w/etc/front-server-auth_key.pem)"
    case "$out" in
        error*) pass "refused: a client certificate for server authentication only ($out)" ;;
        *) fail "refused: a client certificate for server authentication only was admitted ($out)" ;;
    esac
    out="$(front oauth2-proxy-listener SecP256r1MLKEM768,CurveP256 "${FRONT_CERT[@]}")"
    case "$out" in
        *group=SecP256r1MLKEM768*status=200) pass "group: a FIPS client offering SecP256r1MLKEM768 first ends on it" ;;
        *) fail "group: a FIPS client offering SecP256r1MLKEM768 first got '$out'" ;;
    esac
    out="$(front oauth2-proxy-listener "$TRAEFIK_OFFER" "${FRONT_CERT[@]}")"
    case "$out" in
        *group=SecP256r1MLKEM768*status=200) pass "group: Traefik's offer (X25519MLKEM768 first, SecP256r1MLKEM768 second) ends on SecP256r1MLKEM768" ;;
        *) fail "group: Traefik's offer ended '$out'" ;;
    esac
    out="$(front oauth2-proxy-listener X25519MLKEM768 "${FRONT_CERT[@]}")"
    case "$out" in
        error*) pass "group: X25519MLKEM768 alone refused ($out)" ;;
        *) fail "group: X25519MLKEM768 alone was accepted ($out)" ;;
    esac
    out="$(front oauth2-proxy-listener CurveP256 "${FRONT_CERT[@]}")"
    case "$out" in
        *group=P-256*status=200|*group=CurveP256*status=200) pass "group: P-256 only still accepted (ADR 1305 step 1)" ;;
        *) fail "group: P-256 only got '$out'" ;;
    esac
    # Rewrite the listener's SVID in place, as the SPIRE helper does on rotation.
    (cd "$WORK" && svid spiffe-ca "$LISTENER_SPIFFE_ID" 201 svid/lnext && chmod 0644 svid/lnext.pem svid/lnext_key.pem \
        && mv svid/lnext_key.pem svid/listener_key.pem && mv svid/lnext.pem svid/listener.pem)
    out=""
    i=0
    while [ "$i" -lt 10 ]; do
        out="$(front oauth2-proxy-listener "$TRAEFIK_OFFER" "${FRONT_CERT[@]}")"
        case "$out" in *serial=201*) break ;; esac
        i=$((i + 1)); sleep 1
    done
    case "$out" in
        *serial=201*status=200) pass "rotation: a listener SVID rewritten in place is served on the next handshake, without a restart (serial 200 then 201)" ;;
        *) fail "rotation: after rewriting the listener SVID the client saw '$out', want serial 201" ;;
    esac
    code="$(curl -sS --max-time 10 -o /dev/null -w '%{http_code}' "http://127.0.0.1:${OP_LIS_PLAIN}/ping" || true)"
    [ "$code" = "200" ] && pass "transition: the HTTP listener answers /ping beside the mutual listener (200)" \
        || fail "transition: the HTTP listener beside the mutual listener got $code, want 200"
else
    fail "approved: the image did not serve the mutual listener ($(front oauth2-proxy-listener "$TRAEFIK_OFFER" "${FRONT_CERT[@]}"))"
fi
lis_run "$TAG-listener-only" oauth2-proxy-listener-only "$OP_LIS_ONLY_PLAIN" -
only_up=0
i=0
while [ "$i" -lt 30 ]; do
    case "$(front oauth2-proxy-listener-only "$TRAEFIK_OFFER" "${FRONT_CERT[@]}")" in ok*status=200) only_up=1; break ;; esac
    i=$((i + 1)); sleep 1
done
code="$(curl -sS --max-time 5 -o /dev/null -w '%{http_code}' "http://127.0.0.1:${OP_LIS_ONLY_PLAIN}/ping" 2>/dev/null || true)"
if [ "$only_up" = 1 ] && [ "$code" != "200" ]; then
    pass "transition: with --http-address=- the HTTP listener is off and the mutual listener serves (plain got '${code}')"
else
    fail "transition: with --http-address=- the mutual listener served: $only_up, the HTTP listener answered $code"
fi
out="$(timeout 60 docker run --rm --network "$NET" -v "$WORK/etc:/etc/probe:ro" -v "$WORK/svid:/run/spiffe:ro" \
    -e OAUTH2_PROXY_COOKIE_SECRET "$IMAGE" --http-address=:4180 "${LIS_FLAGS[@]}" 2>&1)" && rc=0 || rc=$?
if [ "$rc" -ne 0 ] && printf '%s\n' "$out" | grep -q 'set together or not at all'; then
    pass "start: the image refuses to start with --tls-client-ca-file and no --tls-client-spiffe-id"
else
    fail "start: with --tls-client-ca-file alone the image exited $rc without naming the missing option ($(printf '%s' "$out" | tail -3 | tr '\n' ' ' | head -c 200))"
fi

panicked=""
for c in oauth2-proxy mtls listener listener-only; do
    if docker logs "$TAG-$c" 2>&1 | grep -q 'panic'; then
        panicked="$panicked $c"
        docker logs "$TAG-$c" 2>&1 | grep -A8 'panic' | head -20
    fi
done
[ -z "$panicked" ] && pass "oauth2-proxy logged no panic over the run" \
    || fail "oauth2-proxy logged a panic:$panicked"

if [ "$FAILS" -ne 0 ]; then
    echo "RESULT  $FAILS check(s) failed"
    exit 1
fi
echo "RESULT  every check passed"
