#!/usr/bin/env bash
# Probe for the Ory images built on the Go Cryptographic Module (row 1 of
# docs/design/validated-encryption-every-hop.md, probe spec in its section 2).
#
# Usage: ops/ory-fips/tests/probe.sh <kratos-image> <hydra-image>
#
# It proves, against the running containers:
#   1. The module. Each binary was built with GOFIPS140=v1.0.0-c2097c7c (the
#      snapshot CMVP certificate 5247 covers), and the serving process runs
#      the module in approved mode, read from the process's own environment:
#      Kratos with GODEBUG=fips140=only, Hydra with GODEBUG=fips140=on (Hydra
#      v2.3.0 stops under `only`; see the Dockerfile).
#   2. The hop accepts an approved handshake. Kratos and Hydra serve TLS on
#      their public and admin ports; TLS 1.3 with TLS_AES_256_GCM_SHA384 and
#      ECDHE P-256 connects, and the server certificate verifies.
#   3. The hop refuses what it must. TLS 1.3 offering only
#      TLS_CHACHA20_POLY1305_SHA256, TLS 1.2 offering only
#      ECDHE-ECDSA-CHACHA20-POLY1305, and key exchange offering only X25519
#      are each refused. A Go TLS server outside approved mode accepts all
#      three, so the refusal is the module enforcing approved mode at runtime.
#   4. Sign-in still works end to end in those modes: a Kratos password
#      login, then a Hydra authorization-code flow for that identity, the ID
#      token's RS256 signature verified against Hydra's published keys, and
#      the access token introspected as active.
#   5. The key-exchange group (ADR 1305 decision 7). A TLS client in FIPS
#      mode (tests/tlsgroup, built with GOFIPS140 and run with
#      GODEBUG=fips140=only in the Dockerfile's Go image) connects to each of
#      the four ports three times: offering SecP256r1MLKEM768 first, it ends
#      on SecP256r1MLKEM768; offering X25519MLKEM768 first and
#      SecP256r1MLKEM768 second, it ends on SecP256r1MLKEM768, the server's
#      choice; offering P-256 only, it ends on P-256, as before.
#   6. The database password. In FIPS mode each program refuses to start,
#      with a message naming the rule, when the Postgres password in DSN is
#      shorter than 14 bytes (SCRAM-SHA-256 uses it as an HMAC key; the
#      module approves keys of 112 bits or more): a 13-byte password is
#      refused, a 14-byte password migrates.
#   7. Client certificates (client_auth.go, row 7). With
#      GOAT_TLS_CLIENT_CA_FILE and GOAT_TLS_CLIENT_SPIFFE_IDS set, each
#      program's TLS listeners refuse a connection without a client
#      certificate, with one from another CA, with two URI SANs, or with an ID
#      not in the list, and accept the listed ID; the admin port requires it
#      too. The bundle replaced in place takes effect without a restart: the
#      new CA's certificate connects and the old one is refused. One setting
#      without the other refuses start. Sections 2 to 5 run without the
#      settings, so they show nothing changes when neither is set.
#
# The probe's database connection is local to the probe and plain; database
# TLS is row 5.
#
# Needs: docker, openssl, curl, python3. Runs on bash 3.2.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"

KRATOS_IMAGE="${1:?usage: probe.sh <kratos-image> <hydra-image>}"
HYDRA_IMAGE="${2:?usage: probe.sh <kratos-image> <hydra-image>}"
PG_IMAGE="${PG_IMAGE:-postgres:16.4@sha256:e62fbf9d3e2b49816a32c400ed2dba83e3b361e6833e624024309c35d334b412}"
MODULE="v1.0.0-c2097c7c"
# The FIPS client is built in the same Go image as the Ory binaries.
GO_IMAGE="${GO_IMAGE:-$(sed -n 's/^FROM \(golang:[^ ]*\) AS gobuild$/\1/p' "$HERE/../Dockerfile")}"
[ -n "$GO_IMAGE" ] || { echo "FATAL no gobuild image in $HERE/../Dockerfile"; exit 1; }

KP="${KRATOS_PUBLIC_PORT:-24633}"
KA="${KRATOS_ADMIN_PORT:-24634}"
HP="${HYDRA_PUBLIC_PORT:-24644}"
HA="${HYDRA_ADMIN_PORT:-24645}"
KMP="${KRATOS_MTLS_PUBLIC_PORT:-24653}"
KMA="${KRATOS_MTLS_ADMIN_PORT:-24654}"
HMP="${HYDRA_MTLS_PUBLIC_PORT:-24664}"

TAG="ory-fips-probe-$$"
WORK="$(mktemp -d)"
NET="$TAG"
FAILS=0

pass() { printf 'PASS  %s\n' "$*"; }
fail() { printf 'FAIL  %s\n' "$*"; FAILS=$((FAILS + 1)); }
die() { printf 'FATAL %s\n' "$*"; exit 1; }

cleanup() {
    rc=$?
    if [ "$rc" -ne 0 ] || [ "$FAILS" -ne 0 ]; then
        for c in kratos hydra kratos-mtls hydra-mtls; do
            echo "--- last log lines: $c"
            docker logs --tail 40 "$TAG-$c" 2>&1 || true
        done
    fi
    docker rm -f "$TAG-kratos" "$TAG-hydra" "$TAG-kratos-mtls" "$TAG-hydra-mtls" "$TAG-pg" >/dev/null 2>&1 || true
    docker network rm "$NET" >/dev/null 2>&1 || true
    rm -rf "$WORK"
}
trap cleanup EXIT

rand() { openssl rand -hex 16; }

# --- certificates: a throwaway CA and one ec-p256 server certificate -------
cd "$WORK"
mkdir -p ory
openssl ecparam -name prime256v1 -genkey -noout -out ca.key 2>/dev/null
openssl req -x509 -new -key ca.key -sha256 -days 1 -subj "/CN=ory-fips-probe CA" -out ca.pem 2>/dev/null
openssl ecparam -name prime256v1 -genkey -noout -out ory/tls.key 2>/dev/null
openssl req -new -key ory/tls.key -subj "/CN=ory-fips-probe" -out tls.csr 2>/dev/null
printf 'subjectAltName=IP:127.0.0.1,DNS:kratos,DNS:hydra\nextendedKeyUsage=serverAuth\n' > ext.cnf
openssl x509 -req -in tls.csr -CA ca.pem -CAkey ca.key -CAcreateserial -days 1 -sha256 \
    -extfile ext.cnf -out ory/tls.crt 2>/dev/null
chmod 0644 ory/tls.key ory/tls.crt

# --- configuration ----------------------------------------------------------
cat > ory/identity.schema.json <<'EOF'
{"$id":"probe","$schema":"http://json-schema.org/draft-07/schema#","type":"object","properties":{"traits":{"type":"object","properties":{"email":{"type":"string","format":"email","ory.sh/kratos":{"credentials":{"password":{"identifier":true}}}}},"required":["email"],"additionalProperties":false}}}
EOF

cat > ory/kratos.yaml <<EOF
version: v1.3.1
serve:
  public:
    base_url: https://127.0.0.1:${KP}/
    tls:
      cert: { path: /etc/config/tls.crt }
      key: { path: /etc/config/tls.key }
  admin:
    base_url: https://kratos:4434/
    tls:
      cert: { path: /etc/config/tls.crt }
      key: { path: /etc/config/tls.key }
selfservice:
  default_browser_return_url: https://127.0.0.1:${KP}/
  flows:
    login: { ui_url: "https://127.0.0.1:${KP}/login" }
    registration: { ui_url: "https://127.0.0.1:${KP}/registration" }
    settings: { ui_url: "https://127.0.0.1:${KP}/settings" }
    error: { ui_url: "https://127.0.0.1:${KP}/error" }
  methods:
    password:
      enabled: true
      config: { haveibeenpwned_enabled: false }
identity:
  default_schema_id: probe
  schemas:
    - { id: probe, url: "file:///etc/config/identity.schema.json" }
hashers:
  algorithm: bcrypt
  bcrypt: { cost: 12 }
courier:
  smtp: { connection_uri: "smtp://127.0.0.1:1025/?disable_starttls=true" }
log: { level: warning }
EOF

cat > ory/hydra.yaml <<EOF
serve:
  tls:
    enabled: true
    cert: { path: /etc/config/tls.crt }
    key: { path: /etc/config/tls.key }
urls:
  self:
    issuer: https://127.0.0.1:${HP}/
  login: https://127.0.0.1:9/login
  consent: https://127.0.0.1:9/consent
oauth2:
  hashers:
    algorithm: pbkdf2
log: { level: warn }
EOF

PGPW="$(rand)"
SECRETS_COOKIE="$(rand)"
SECRETS_CIPHER="$(rand)"
SECRETS_SYSTEM="$(rand)$(rand)"
export POSTGRES_PASSWORD="$PGPW" SECRETS_COOKIE SECRETS_CIPHER SECRETS_SYSTEM

# --- bring-up ---------------------------------------------------------------
docker network create "$NET" >/dev/null
docker run -d --name "$TAG-pg" --network "$NET" --network-alias pg \
    -e POSTGRES_PASSWORD "$PG_IMAGE" >/dev/null
i=0
until docker exec "$TAG-pg" pg_isready -U postgres -h 127.0.0.1 >/dev/null 2>&1; do
    i=$((i + 1)); [ "$i" -lt 60 ] || die "postgres did not become ready"; sleep 1
done
for db in kratos hydra; do
    docker exec -u postgres "$TAG-pg" psql -q -U postgres -c "CREATE DATABASE $db" >/dev/null
done

KRATOS_DSN="postgres://postgres:${PGPW}@pg:5432/kratos?sslmode=disable"
HYDRA_DSN="postgres://postgres:${PGPW}@pg:5432/hydra?sslmode=disable"

# The DSN reaches each container from this script's environment by name,
# never on a command line.
ory_run() { # <name> <image> <dsn> <extra docker args...> -- <command...>
    name="$1"; image="$2"; dsn="$3"; shift 3
    DSN="$dsn" docker run "$@" --network "$NET" -e DSN -e SECRETS_COOKIE -e SECRETS_CIPHER \
        -e SECRETS_SYSTEM -v "$WORK/ory:/etc/config:ro" "$image" "${ORY_CMD[@]}"
}

ORY_CMD=(migrate -c /etc/config/kratos.yaml sql -e --yes)
ory_run kratos-migrate "$KRATOS_IMAGE" "$KRATOS_DSN" --rm >/dev/null \
    && pass "kratos migrations ran" || die "kratos migrate failed"
ORY_CMD=(migrate -c /etc/config/hydra.yaml sql -e --yes)
ory_run hydra-migrate "$HYDRA_IMAGE" "$HYDRA_DSN" --rm >/dev/null \
    && pass "hydra migrations ran" || die "hydra migrate failed"

# --- 6. the database password (dsn_password.go) ------------------------------
# Postgres SCRAM-SHA-256 uses the password as an HMAC key; the module approves
# keys of 112 bits or more. A 13-byte password is refused at startup with a
# message naming the rule, not a panic inside the first connection; a 14-byte
# password migrates.
PW13="$(rand | cut -c1-13)"; PW14="$(rand | cut -c1-14)"
docker exec -u postgres "$TAG-pg" psql -q -U postgres \
    -c "CREATE ROLE pw13 LOGIN PASSWORD '$PW13'" -c "CREATE ROLE pw14 LOGIN PASSWORD '$PW14'" \
    -c "CREATE DATABASE kratos14 OWNER pw14" -c "CREATE DATABASE hydra14 OWNER pw14" >/dev/null
for c in kratos hydra; do
    case "$c" in kratos) img="$KRATOS_IMAGE" ;; hydra) img="$HYDRA_IMAGE" ;; esac
    ORY_CMD=(migrate -c "/etc/config/$c.yaml" sql -e --yes)
    rc=0
    out="$(ory_run "$c-pw13" "$img" "postgres://pw13:${PW13}@pg:5432/${c}14?sslmode=disable" --rm 2>&1)" || rc=$?
    if [ "$rc" -ne 0 ] && printf '%s\n' "$out" | grep -qF "goat FIPS: refusing to start: the database password in DSN is 13 bytes" \
        && ! printf '%s\n' "$out" | grep -q '^panic:'; then
        pass "$c refuses a 13-byte database password at startup, naming the 14-byte rule"
    else
        fail "$c with a 13-byte database password: exit $rc, $(printf '%s\n' "$out" | grep -m1 -E 'panic|goat FIPS|applied successfully' | cut -c1-160)"
    fi
    if ory_run "$c-pw14" "$img" "postgres://pw14:${PW14}@pg:5432/${c}14?sslmode=disable" --rm >/dev/null 2>&1; then
        pass "$c migrates with a 14-byte database password"
    else
        fail "$c does not migrate with a 14-byte database password"
    fi
done

ORY_CMD=(serve -c /etc/config/kratos.yaml)
ory_run kratos "$KRATOS_IMAGE" "$KRATOS_DSN" -d --name "$TAG-kratos" --network-alias kratos \
    -p "127.0.0.1:${KP}:4433" -p "127.0.0.1:${KA}:4434" >/dev/null
ORY_CMD=(serve -c /etc/config/hydra.yaml all)
ory_run hydra "$HYDRA_IMAGE" "$HYDRA_DSN" -d --name "$TAG-hydra" --network-alias hydra \
    -p "127.0.0.1:${HP}:4444" -p "127.0.0.1:${HA}:4445" >/dev/null

C=(curl -sS --fail-with-body --cacert "$WORK/ca.pem" --max-time 30)
i=0
until "${C[@]}" -o /dev/null "https://127.0.0.1:${KA}/admin/health/ready" 2>/dev/null \
    && "${C[@]}" -o /dev/null "https://127.0.0.1:${HA}/health/ready" 2>/dev/null; do
    i=$((i + 1))
    if [ "$i" -ge 90 ]; then
        "${C[@]}" -o /dev/null "https://127.0.0.1:${KA}/admin/health/ready" || true
        "${C[@]}" -o /dev/null "https://127.0.0.1:${HA}/health/ready" || true
        die "kratos and hydra did not become ready over TLS"
    fi
    sleep 1
done
pass "kratos and hydra ready over TLS"

# --- 1. the module ----------------------------------------------------------
for c in kratos hydra; do
    case "$c" in kratos) mode=only ;; hydra) mode=on ;; esac
    bin="$WORK/$c.bin"
    docker cp -q "$TAG-$c:/usr/bin/$c" "$bin"
    if grep -a -q -F "$(printf '\tGOFIPS140=%s' "$MODULE")" "$bin"; then
        pass "$c binary built with GOFIPS140=$MODULE"
    else
        fail "$c binary does not carry GOFIPS140=$MODULE"
    fi
    if docker exec "$TAG-$c" cat /proc/1/environ | tr '\0' '\n' | grep -qx "GODEBUG=fips140=$mode"; then
        pass "$c serving process runs with GODEBUG=fips140=$mode"
    else
        fail "$c serving process does not run with GODEBUG=fips140=$mode"
    fi
    rm -f "$bin"
done

# --- 2 and 3. the TLS hops --------------------------------------------------
tls() { # <port> <openssl s_client args...>; prints the negotiated cipher or nothing
    port="$1"; shift
    out="$(openssl s_client -connect "127.0.0.1:${port}" -servername 127.0.0.1 \
        -CAfile "$WORK/ca.pem" -verify_return_error "$@" </dev/null 2>&1 || true)"
    if printf '%s\n' "$out" | grep -q 'Verify return code: 0 (ok)'; then
        printf '%s\n' "$out" | sed -n 's/.*Cipher is \([A-Z0-9_-]*\).*/\1/p' | grep -v '^0000$' | head -1
    fi
}

for hop in "kratos-public:$KP" "kratos-admin:$KA" "hydra-public:$HP" "hydra-admin:$HA"; do
    name="${hop%%:*}"; port="${hop##*:}"
    got="$(tls "$port" -tls1_3 -ciphersuites TLS_AES_256_GCM_SHA384 -groups P-256)"
    [ "$got" = "TLS_AES_256_GCM_SHA384" ] \
        && pass "$name accepts TLS 1.3 AES-256-GCM over P-256, certificate verified" \
        || fail "$name did not complete TLS 1.3 AES-256-GCM over P-256 (got '${got}')"

    got="$(tls "$port" -tls1_3 -ciphersuites TLS_CHACHA20_POLY1305_SHA256 -groups P-256)"
    [ -z "$got" ] && pass "$name refuses TLS 1.3 ChaCha20-Poly1305" \
        || fail "$name accepted TLS 1.3 ChaCha20-Poly1305 ($got)"

    got="$(tls "$port" -tls1_2 -cipher ECDHE-ECDSA-CHACHA20-POLY1305)"
    [ -z "$got" ] && pass "$name refuses TLS 1.2 ChaCha20-Poly1305" \
        || fail "$name accepted TLS 1.2 ChaCha20-Poly1305 ($got)"

    got="$(tls "$port" -tls1_3 -ciphersuites TLS_AES_256_GCM_SHA384 -groups X25519)"
    [ -z "$got" ] && pass "$name refuses X25519-only key exchange" \
        || fail "$name accepted X25519-only key exchange ($got)"
done

# --- 5. the key-exchange group ----------------------------------------------
# One container builds the client once and runs every offer against every
# port over the probe's network, by the names the certificate carries.
OFFERS="SecP256r1MLKEM768,CurveP256 X25519MLKEM768,SecP256r1MLKEM768,CurveP256 CurveP256"
GROUPS_OUT="$(docker run --rm --network "$NET" \
    -v "$HERE/tlsgroup:/src:ro" -v "$WORK/ca.pem:/ca.pem:ro" \
    -e GOFIPS140="$MODULE" -e GOTOOLCHAIN=local -e CGO_ENABLED=0 -e OFFERS="$OFFERS" \
    "$GO_IMAGE" sh -c '
        go build -trimpath -o /tmp/tlsgroup /src/main.go || exit 3
        go version -m /tmp/tlsgroup | grep -q "GOFIPS140=$GOFIPS140" || { echo "client lacks GOFIPS140"; exit 3; }
        for offer in $OFFERS; do
            GODEBUG=fips140=only /tmp/tlsgroup -ca /ca.pem -groups "$offer" \
                kratos-public=kratos:4433 kratos-admin=kratos:4434 \
                hydra-public=hydra:4444 hydra-admin=hydra:4445 | sed "s/^/$offer /"
        done' 2>&1)" || true
group_of() { # <offer> <port name>
    printf '%s\n' "$GROUPS_OUT" | awk -v o="$1" -v n="$2" '$1 == o && $2 == n { $1 = ""; $2 = ""; sub(/^  /, ""); print; exit }'
}
for name in kratos-public kratos-admin hydra-public hydra-admin; do
    got="$(group_of SecP256r1MLKEM768,CurveP256 "$name")"
    [ "$got" = "SecP256r1MLKEM768" ] \
        && pass "$name negotiates SecP256r1MLKEM768 with a FIPS client offering it first" \
        || fail "$name with a FIPS client offering SecP256r1MLKEM768 first ended on '${got}'"

    got="$(group_of X25519MLKEM768,SecP256r1MLKEM768,CurveP256 "$name")"
    [ "$got" = "SecP256r1MLKEM768" ] \
        && pass "$name picks SecP256r1MLKEM768 when a FIPS client offers X25519MLKEM768 first" \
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

# --- 4. sign-in end to end --------------------------------------------------
json() { python3 -I -c 'import json,sys; d=json.load(sys.stdin)
for k in sys.argv[1].split("."): d=d[k] if not k.isdigit() else d[int(k)]
print(d)' "$1"; }
location() { sed -n 's/^[Ll]ocation: *//p' | tr -d '\r' | head -1; }
query() { python3 -I -c 'import sys,urllib.parse as u; print(u.parse_qs(u.urlsplit(sys.argv[1]).query)[sys.argv[2]][0])' "$1" "$2"; }

EMAIL="probe-$(rand | cut -c1-8)@example.org"
PASSWORD="Probe-$(rand)-pw"

IDENT="$(printf '{"schema_id":"probe","traits":{"email":"%s"},"credentials":{"password":{"config":{"password":"%s"}}}}' "$EMAIL" "$PASSWORD" \
    | "${C[@]}" -X POST -H 'Content-Type: application/json' --data-binary @- "https://127.0.0.1:${KA}/admin/identities")" \
    || die "kratos identity create failed: $IDENT"
IDENT_ID="$(printf '%s' "$IDENT" | json id)"

FLOW="$("${C[@]}" "https://127.0.0.1:${KP}/self-service/login/api")" || die "kratos login flow failed: $FLOW"
ACTION="$(printf '%s' "$FLOW" | json ui.action)"
LOGIN="$(printf '{"method":"password","identifier":"%s","password":"%s"}' "$EMAIL" "$PASSWORD" \
    | "${C[@]}" -X POST -H 'Content-Type: application/json' --data-binary @- "$ACTION")" \
    || die "kratos password login failed: $LOGIN"
SESSION="$(printf '%s' "$LOGIN" | json session_token)"
WHO="$("${C[@]}" -H "X-Session-Token: $SESSION" "https://127.0.0.1:${KP}/sessions/whoami" | json identity.id)"
[ "$WHO" = "$IDENT_ID" ] && pass "kratos password login returns a session for the identity" \
    || fail "kratos whoami returned '$WHO', expected '$IDENT_ID'"

REDIRECT="https://127.0.0.1:9/cb"
CLIENT="$("${C[@]}" -X POST -H 'Content-Type: application/json' "https://127.0.0.1:${HA}/admin/clients" \
    -d "{\"grant_types\":[\"authorization_code\"],\"response_types\":[\"code\"],\"scope\":\"openid\",\"redirect_uris\":[\"$REDIRECT\"],\"token_endpoint_auth_method\":\"client_secret_basic\"}")" \
    || die "hydra client create failed: $CLIENT"
CID="$(printf '%s' "$CLIENT" | json client_id)"
CSECRET="$(printf '%s' "$CLIENT" | json client_secret)"

JAR="$WORK/jar"
STATE="$(rand)"; NONCE="$(rand)"
B=("${C[@]}" -c "$JAR" -b "$JAR" -o /dev/null -D -)
LOC="$("${B[@]}" "https://127.0.0.1:${HP}/oauth2/auth?client_id=${CID}&response_type=code&scope=openid&redirect_uri=${REDIRECT}&state=${STATE}&nonce=${NONCE}" | location)"
LC="$(query "$LOC" login_challenge)"
NEXT="$("${C[@]}" -X PUT -H 'Content-Type: application/json' -d "{\"subject\":\"$IDENT_ID\"}" \
    "https://127.0.0.1:${HA}/admin/oauth2/auth/requests/login/accept?login_challenge=${LC}" | json redirect_to)"
LOC="$("${B[@]}" "$NEXT" | location)"
CC="$(query "$LOC" consent_challenge)"
NEXT="$("${C[@]}" -X PUT -H 'Content-Type: application/json' -d '{"grant_scope":["openid"]}' \
    "https://127.0.0.1:${HA}/admin/oauth2/auth/requests/consent/accept?consent_challenge=${CC}" | json redirect_to)"
LOC="$("${B[@]}" "$NEXT" | location)"
CODE="$(query "$LOC" code)"
[ "$(query "$LOC" state)" = "$STATE" ] || fail "hydra returned a different state"

TOKENS="$("${C[@]}" -u "${CID}:${CSECRET}" -d grant_type=authorization_code -d "code=${CODE}" \
    --data-urlencode "redirect_uri=${REDIRECT}" "https://127.0.0.1:${HP}/oauth2/token")" \
    || die "hydra token exchange failed: $TOKENS"
pass "hydra authorization-code flow issued tokens for the kratos identity"

JWKS="$("${C[@]}" "https://127.0.0.1:${HP}/.well-known/jwks.json")"
printf '%s' "$TOKENS" > "$WORK/tokens.json"
printf '%s' "$JWKS" > "$WORK/jwks.json"
if python3 -I - "$WORK/tokens.json" "$WORK/jwks.json" "https://127.0.0.1:${HP}/" "$CID" "$IDENT_ID" "$NONCE" <<'PY'
# RS256 (RSASSA-PKCS1-v1_5 with SHA-256) verified with the standard library only.
import base64, hashlib, json, sys
tokens, jwks, iss, aud, sub, nonce = sys.argv[1:7]
idt = json.load(open(tokens))["id_token"]
def b64(s): return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))
h, p, s = idt.split(".")
hdr, claims = json.loads(b64(h)), json.loads(b64(p))
assert hdr["alg"] == "RS256", hdr
key = next(k for k in json.load(open(jwks))["keys"] if k["kid"] == hdr["kid"])
n = int.from_bytes(b64(key["n"]), "big"); e = int.from_bytes(b64(key["e"]), "big")
k = (n.bit_length() + 7) // 8
em = pow(int.from_bytes(b64(s), "big"), e, n).to_bytes(k, "big")
di = bytes.fromhex("3031300d060960864801650304020105000420") + hashlib.sha256((h + "." + p).encode()).digest()
assert em == b"\x00\x01" + b"\xff" * (k - len(di) - 3) + b"\x00" + di, "signature does not verify"
assert claims["iss"] == iss and aud in claims["aud"] and claims["sub"] == sub and claims["nonce"] == nonce, claims
print("id_token RS256 signature verified; key %d bits; iss, aud, sub and nonce match" % n.bit_length())
PY
then pass "hydra ID token verifies against hydra's published keys"
else fail "hydra ID token did not verify"
fi

ACCESS="$(printf '%s' "$TOKENS" | json access_token)"
INTRO="$("${C[@]}" -d "token=${ACCESS}" "https://127.0.0.1:${HA}/admin/oauth2/introspect")"
if [ "$(printf '%s' "$INTRO" | json active)" = "True" ] && [ "$(printf '%s' "$INTRO" | json sub)" = "$IDENT_ID" ]; then
    pass "hydra introspects the access token as active for the identity"
else
    fail "hydra introspection: $INTRO"
fi

# --- 7. client certificates (client_auth.go) --------------------------------
# A second Kratos and Hydra with the client-certificate settings. The bundle
# sits in a mounted directory, so a bundle replaced there is the one the
# container sees.
ID="spiffe://example.org/traefik"
mkdir -p "$WORK/clientca"
mkca() { # <name>: <name>.key, <name>.pem
    openssl ecparam -name prime256v1 -genkey -noout -out "$1.key" 2>/dev/null
    openssl req -x509 -new -key "$1.key" -sha256 -days 1 -subj "/CN=$1" -out "$1.pem" 2>/dev/null
}
mkleaf() { # <ca> <name> <subjectAltName>: <name>.key, <name>.crt
    openssl ecparam -name prime256v1 -genkey -noout -out "$2.key" 2>/dev/null
    openssl req -new -key "$2.key" -subj "/CN=$2" -out "$2.csr" 2>/dev/null
    printf 'subjectAltName=%s\nextendedKeyUsage=clientAuth\n' "$3" > "$2.cnf"
    openssl x509 -req -in "$2.csr" -CA "$1.pem" -CAkey "$1.key" -CAcreateserial -days 1 -sha256 \
        -extfile "$2.cnf" -out "$2.crt" 2>/dev/null
}
mkca clientca; mkca otherca
mkleaf clientca good "URI:$ID"
mkleaf clientca twouri "URI:$ID,URI:spiffe://example.org/other"
mkleaf clientca wrongid "URI:spiffe://example.org/other"
mkleaf otherca othergood "URI:$ID"
cp clientca.pem "$WORK/clientca/bundle.pem"
chmod 0755 "$WORK/clientca"; chmod 0644 "$WORK/clientca/bundle.pem"
MTLS=(-e GOAT_TLS_CLIENT_CA_FILE=/etc/goat-clientca/bundle.pem -e "GOAT_TLS_CLIENT_SPIFFE_IDS=$ID"
    -v "$WORK/clientca:/etc/goat-clientca:ro")

for c in kratos hydra; do
    case "$c" in kratos) img="$KRATOS_IMAGE" ;; hydra) img="$HYDRA_IMAGE" ;; esac
    rc=0
    out="$(docker run --rm -e GOAT_TLS_CLIENT_CA_FILE=/etc/goat-clientca/bundle.pem \
        -v "$WORK/clientca:/etc/goat-clientca:ro" "$img" version 2>&1)" || rc=$?
    if [ "$rc" -eq 2 ] && printf '%s\n' "$out" | grep -qF "goat TLS client auth: refusing to start: GOAT_TLS_CLIENT_CA_FILE and GOAT_TLS_CLIENT_SPIFFE_IDS are set together or not at all"; then
        pass "$c refuses to start with GOAT_TLS_CLIENT_CA_FILE set and GOAT_TLS_CLIENT_SPIFFE_IDS not"
    else
        fail "$c with one client-certificate setting: exit $rc, $(printf '%s\n' "$out" | head -1 | cut -c1-160)"
    fi
done

ORY_CMD=(serve -c /etc/config/kratos.yaml)
ory_run kratos-mtls "$KRATOS_IMAGE" "$KRATOS_DSN" -d --name "$TAG-kratos-mtls" "${MTLS[@]}" \
    -p "127.0.0.1:${KMP}:4433" -p "127.0.0.1:${KMA}:4434" >/dev/null
ORY_CMD=(serve -c /etc/config/hydra.yaml all)
ory_run hydra-mtls "$HYDRA_IMAGE" "$HYDRA_DSN" -d --name "$TAG-hydra-mtls" "${MTLS[@]}" \
    -p "127.0.0.1:${HMP}:4444" >/dev/null

mget() { # <port> <path> [<client cert name>]: succeeds when the request is answered 200
    if [ -n "${3:-}" ]; then
        "${C[@]}" -o /dev/null --cert "$WORK/$3.crt" --key "$WORK/$3.key" "https://127.0.0.1:$1$2" 2>/dev/null
    else
        "${C[@]}" -o /dev/null "https://127.0.0.1:$1$2" 2>/dev/null
    fi
}
i=0
until mget "$KMP" /health/ready good && mget "$HMP" /health/ready good; do
    i=$((i + 1)); [ "$i" -lt 90 ] || die "kratos-mtls and hydra-mtls did not become ready"; sleep 1
done
for hop in "kratos-public:$KMP" "hydra-public:$HMP"; do
    name="${hop%%:*}"; port="${hop##*:}"
    mget "$port" /health/ready good && pass "$name with client auth accepts the listed SPIFFE ID" \
        || fail "$name with client auth refused the listed SPIFFE ID"
    for bad in "no client certificate:" "a certificate from another CA:othergood" \
        "two URI SANs:twouri" "an ID not in the list:wrongid"; do
        what="${bad%%:*}"; cert="${bad##*:}"
        mget "$port" /health/ready "$cert" && fail "$name with client auth accepted $what" \
            || pass "$name with client auth refuses $what"
    done
done
if ! mget "$KMA" /admin/health/ready && mget "$KMA" /admin/health/ready good; then
    pass "kratos-admin with client auth refuses no certificate and accepts the listed ID (every TLS listener)"
else
    fail "kratos-admin with client auth does not require the client certificate"
fi

# The bundle replaced in place: another CA. No restart.
sleep 1
cp otherca.pem "$WORK/clientca/bundle.new" && mv "$WORK/clientca/bundle.new" "$WORK/clientca/bundle.pem"
chmod 0644 "$WORK/clientca/bundle.pem"
for hop in "kratos-public:$KMP" "hydra-public:$HMP"; do
    name="${hop%%:*}"; port="${hop##*:}"
    if mget "$port" /health/ready othergood && ! mget "$port" /health/ready good; then
        pass "$name takes a replaced bundle without a restart: the new CA connects, the old is refused"
    else
        fail "$name after the bundle was replaced: new CA or old CA not as expected"
    fi
done

if [ "$FAILS" -ne 0 ]; then
    echo "ory-fips probe: $FAILS check(s) failed"
    exit 1
fi
echo "ory-fips probe: every check passed"
