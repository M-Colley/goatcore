#!/usr/bin/env bash
# ory-backend-mtls-probe.sh: the front door (Traefik) to Kratos's and Hydra's
# public listeners over mutual TLS with SPIFFE certificates (ADR 1302
# decisions 2 and 4, ADR 1305 decision 1; validated-encryption-every-hop.md
# section 1 row 7).
#
# It starts a SPIRE server and agent and takes real SVIDs from them for
# spiffe://<td>/kratos, spiffe://<td>/hydra and a third identity; Traefik takes
# its own, spiffe://<td>/traefik, from the agent's Workload API (selector
# unix:uid:0). Traefik runs the services to Kratos and Hydra and their
# serversTransports as a front door's template renders them with
# traefik_backend_mtls and ory_backend_mtls on (ory-backend-mtls/render.py),
# chosen by ORY_PROBE_TEMPLATE:
#   acme (default) traefik-acme/mgmt-dynamic.yml.j2: kratos-api, hydra
#   lan            lan-traefik/lan-mgmt-dynamic.yml.j2: lan-kratos-api, lan-hydra
#   both           the two files side by side in Traefik's dynamic directory,
#                  as on a management host with both front doors; the LAN
#                  file's routers answer lan-<host>
# Kratos and Hydra run the FIPS images with TLS on their public listeners only
# (serve.public.tls with the SVID files), GOAT_TLS_CLIENT_CA_FILE set to the
# SPIRE bundle and GOAT_TLS_CLIENT_SPIFFE_IDS set to the IDs the ory role
# admits: Kratos the selfservice UI and Traefik, Hydra NetBird management and
# Traefik. Between Traefik and each, hoptap relays the hop unchanged and
# reports its handshake.
#
# Checks, printed in the shared probe format with an id (om-k<N> for Kratos,
# om-h<N> for Hydra):
#   module    1, 2 the binary carries GOFIPS140 and runs the module in approved
#             mode (Kratos GODEBUG=fips140=only, Hydra fips140=on)
#   approved  3 a request through Traefik reaches the listener (Kratos
#             /health/ready, Hydra's OpenID discovery); 4 the hop carried TLS
#             1.3 with AES-GCM; 5 the listener completes TLS 1.3 AES-256-GCM
#             over P-256 with Traefik's SVID, its SVID verified against the
#             SPIRE bundle
#   refused   at the listener: 6 no client certificate; 7 a valid SVID that is
#             not listed; 8 TLS 1.3 ChaCha20 only; 9 TLS 1.2 ChaCha20 only;
#             10 X25519 only; 11 X25519MLKEM768 only (a FIPS Go client); and at
#             Traefik: 12 the listener restarted with another SVID is refused
#             (HTTP 5xx)
#   group     13 Traefik's handshake ends on SecP256r1MLKEM768 after one
#             HelloRetryRequest (its SPIFFE transport takes no group list);
#             14 a FIPS Go client offering SecP256r1MLKEM768 first ends on it
#   both      15 a request through the LAN file's router reaches the listener;
#             16 that router refuses the listener with another SVID (HTTP 5xx);
#             om-d1 Traefik skips the LAN file's spiffe-kratos and
#             spiffe-hydra as already configured; om-d2 it logs no resource
#             defined twice with different configurations
#
# Negative control: ORY_PROBE_CONTROL=no-client-auth runs the same images
# without GOAT_TLS_CLIENT_CA_FILE and GOAT_TLS_CLIENT_SPIFFE_IDS; checks 6 and
# 7 must then fail for both.
#
# Usage: ory-backend-mtls-probe.sh KRATOS_IMAGE HYDRA_IMAGE TRAEFIK_IMAGE SPIRE_SERVER_IMAGE SPIRE_AGENT_IMAGE
# Needs: docker, openssl 3, curl, python3 with ansible-playbook, jinja2 and
# pyyaml. Bash 3.2. Exit 0 when every check passes, 1 on a failed check, 2 on
# bad arguments.
set -euo pipefail

usage() {
    echo "usage: ory-backend-mtls-probe.sh KRATOS_IMAGE HYDRA_IMAGE TRAEFIK_IMAGE SPIRE_SERVER_IMAGE SPIRE_AGENT_IMAGE" >&2
    exit 2
}
[ "$#" -eq 5 ] || usage
KRATOS_IMAGE="$1"; HYDRA_IMAGE="$2"; TRAEFIK_IMAGE="$3"; SERVER_IMAGE="$4"; AGENT_IMAGE="$5"
CONTROL="${ORY_PROBE_CONTROL:-}"
case "$CONTROL" in ""|no-client-auth) ;; *) usage ;; esac
TEMPLATE="${ORY_PROBE_TEMPLATE:-acme}"
case "$TEMPLATE" in acme|lan|both) ;; *) usage ;; esac

HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../../../../.." && pwd)"
PG_IMAGE="${PG_IMAGE:-postgres:16.4@sha256:e62fbf9d3e2b49816a32c400ed2dba83e3b361e6833e624024309c35d334b412}"
GO_IMAGE="${GO_IMAGE:-$(sed -n 's/^FROM \(golang:[^ ]*\) AS gobuild$/\1/p' "$REPO/ops/ory-fips/Dockerfile")}"
[ -n "$GO_IMAGE" ] || { echo "FATAL no gobuild image in ops/ory-fips/Dockerfile" >&2; exit 2; }
MODULE="v1.0.0-c2097c7c"

# The render test's goatnet: site zagros-b.
TD="zagros-b.zagros.example.org"
KRATOS_HOST="auth.$TD"
HYDRA_HOST="oauth2.$TD"
TRAEFIK_ID="spiffe://$TD/traefik"
KRATOS_ID="spiffe://$TD/kratos"
HYDRA_ID="spiffe://$TD/hydra"
OTHER_ID="spiffe://$TD/ory-other"
KRATOS_CLIENTS="spiffe://$TD/selfservice-ui,$TRAEFIK_ID"
HYDRA_CLIENTS="spiffe://$TD/management-a,$TRAEFIK_ID"
SERVER_SOCK="/tmp/spire-server/private/api.sock"
AGENT_SOCK_DIR="/run/spire/sockets"

TAG="ory-backend-mtls-$$"
WORK="$(mktemp -d)"
NET="$TAG"
FAILS=0
PROBE="ory-backend-mtls-probe"

pass() { printf 'PASS  %s\n' "$*"; }
fail() { printf 'FAIL  %s\n' "$*"; FAILS=$((FAILS + 1)); }
die() { printf 'FAIL  setup: %s\n' "$*"; FAILS=$((FAILS + 1)); exit 1; }

cleanup() {
    rc=$?
    if [ "$rc" -ne 0 ] || [ "$FAILS" -ne 0 ]; then
        for c in server agent kratos hydra tap-kratos tap-hydra traefik; do
            docker inspect "$TAG-$c" >/dev/null 2>&1 || continue
            echo "--- last log lines: $c"
            docker logs --tail 30 "$TAG-$c" 2>&1 | grep -v -i -E 'password|secret|token=|dsn' || true
        done
    fi
    for c in traefik tap-kratos tap-hydra kratos hydra agent server pg; do docker rm -f "$TAG-$c" >/dev/null 2>&1 || true; done
    docker network rm "$NET" >/dev/null 2>&1 || true
    rm -rf "$WORK"
    if [ "$FAILS" -eq 0 ] && [ "$rc" -eq 0 ]; then
        echo "$PROBE: every part passed"
    elif [ "$FAILS" -eq 0 ]; then
        echo "$PROBE: setup failed (exit $rc) before any part ran"
    else
        echo "$PROBE: $FAILS part(s) failed"
        [ "$rc" -eq 2 ] || rc=1
    fi
    exit "$rc"
}
trap cleanup EXIT

srv() { docker exec "$TAG-server" /opt/spire/bin/spire-server "$@" -socketPath "$SERVER_SOCK"; }
wait_for() { # <seconds> <command...>
    n="$1"; shift; i=0
    until "$@" >/dev/null 2>&1; do i=$((i + 1)); [ "$i" -lt "$n" ] || return 1; sleep 1; done
}
port_of() { { docker port "$1" "$2/tcp" 2>/dev/null || true; } | sed -n 's/^127\.0\.0\.1:\([0-9]*\)$/\1/p' | head -1; }
rand() { openssl rand -hex 16; }

# --- Traefik's side as it renders ----------------------------------------------
mkdir -p "$WORK/etc" "$WORK/bin" "$WORK/server" "$WORK/agent" "$WORK/sock" "$WORK/traefik" "$WORK/ory" \
    "$WORK/svid-kratos" "$WORK/svid-hydra" "$WORK/svid-traefik" "$WORK/svid-other" \
    "$WORK/kratos" "$WORK/hydra" "$WORK/other"
python3 "$HERE/ory-backend-mtls/render.py" "$WORK/traefik" "$KRATOS_HOST" "$HYDRA_HOST" "$TEMPLATE" \
    || die "could not render Traefik's services to Kratos and Hydra ($TEMPLATE)"
for f in "$WORK"/traefik/*.yml; do
    grep -q 'url: https://kratos:4433' "$f" || die "$(basename "$f"): the rendered service to Kratos does not dial https://kratos:4433"
    grep -q 'url: https://hydra:4444' "$f" || die "$(basename "$f"): the rendered service to Hydra does not dial https://hydra:4444"
done
echo "template: $TEMPLATE ($(cd "$WORK/traefik" && ls ./*.yml | sed 's|^\./||' | tr '\n' ' ' | sed 's/ $//'))"

# --- hoptap and tlsgroup, built with GOFIPS140 in the Ory images' Go image ------
docker run --rm --user "$(id -u):$(id -g)" \
    -v "$REPO/ops/ansible/roles/oauth2-proxy-surface/tests/upstream-mtls-e2e/hoptap:/src/hoptap:ro" \
    -v "$HERE/backend-mtls/tlsgroup:/src/tlsgroup:ro" \
    -v "$WORK/bin:/out" -e HOME=/tmp -e GOCACHE=/tmp/gocache -e GOFIPS140="$MODULE" -e GOTOOLCHAIN=local -e CGO_ENABLED=0 \
    "$GO_IMAGE" sh -c '
        set -e
        for p in hoptap tlsgroup; do
            go build -trimpath -o "/out/$p" "/src/$p/main.go"
            go version -m "/out/$p" | grep -q "GOFIPS140=$GOFIPS140"
        done' || die "could not build hoptap and tlsgroup with GOFIPS140=$MODULE"

# --- Kratos and Hydra configuration: TLS on the public listeners only ----------
cat > "$WORK/ory/identity.schema.json" <<'EOF'
{"$id":"probe","$schema":"http://json-schema.org/draft-07/schema#","type":"object","properties":{"traits":{"type":"object","properties":{"email":{"type":"string","format":"email","ory.sh/kratos":{"credentials":{"password":{"identifier":true}}}}},"required":["email"],"additionalProperties":false}}}
EOF
cat > "$WORK/ory/kratos.yaml" <<EOF
version: v1.3.1
serve:
  public:
    base_url: https://$KRATOS_HOST/
    tls:
      cert: { path: /etc/goat-svid/svid.pem }
      key: { path: /etc/goat-svid/svid-key.pem }
  admin:
    base_url: http://kratos:4434/
selfservice:
  default_browser_return_url: https://$KRATOS_HOST/
  flows:
    login: { ui_url: "https://$KRATOS_HOST/login" }
    registration: { ui_url: "https://$KRATOS_HOST/registration" }
    settings: { ui_url: "https://$KRATOS_HOST/settings" }
    error: { ui_url: "https://$KRATOS_HOST/error" }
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
cat > "$WORK/ory/hydra.yaml" <<EOF
serve:
  public:
    tls:
      enabled: true
      cert: { path: /etc/goat-svid/svid.pem }
      key: { path: /etc/goat-svid/svid-key.pem }
urls:
  self:
    issuer: https://$HYDRA_HOST/
  login: https://$KRATOS_HOST/login
  consent: https://$KRATOS_HOST/consent
oauth2:
  hashers:
    algorithm: pbkdf2
log: { level: warn }
EOF
chmod 0644 "$WORK"/ory/*

# --- SPIRE: server, agent, four entries ---------------------------------------
cat > "$WORK/server/server.conf" <<EOF
server {
  bind_address = "0.0.0.0"
  bind_port    = "8081"
  socket_path  = "$SERVER_SOCK"
  trust_domain = "$TD"
  data_dir     = "/opt/spire/data/server"
  log_level    = "INFO"
  ca_key_type  = "ec-p256"
}
plugins {
  DataStore "sql" {
    plugin_data {
      database_type     = "postgres"
      connection_string = "dbname=spire user=postgres password=\${SPIRE_DB_PASSWORD} host=pg port=5432 sslmode=disable"
    }
  }
  KeyManager "disk" {
    plugin_data { keys_path = "/opt/spire/data/server/keys.json" }
  }
  NodeAttestor "join_token" {
    plugin_data {}
  }
}
EOF
cat > "$WORK/agent/agent.conf" <<EOF
agent {
  data_dir          = "/opt/spire/data/agent"
  log_level         = "INFO"
  server_address    = "spire-server"
  server_port       = "8081"
  socket_path       = "$AGENT_SOCK_DIR/agent.sock"
  trust_bundle_path = "/run/spire/config/bundle.pem"
  trust_domain      = "$TD"
}
plugins {
  NodeAttestor "join_token" {
    plugin_data {}
  }
  KeyManager "memory" {
    plugin_data {}
  }
  WorkloadAttestor "unix" {
    plugin_data {}
  }
}
EOF
chmod 0755 "$WORK" "$WORK"/server "$WORK"/agent "$WORK"/sock "$WORK"/etc "$WORK"/bin "$WORK"/traefik "$WORK"/ory \
    "$WORK"/kratos "$WORK"/hydra "$WORK"/other
chmod 0644 "$WORK/server/server.conf" "$WORK/agent/agent.conf"
chmod 0777 "$WORK"/svid-kratos "$WORK"/svid-hydra "$WORK"/svid-traefik "$WORK"/svid-other

POSTGRES_PASSWORD="$(rand)"
SPIRE_DB_PASSWORD="$POSTGRES_PASSWORD"
SECRETS_COOKIE="$(rand)"
SECRETS_CIPHER="$(rand)"
SECRETS_SYSTEM="$(rand)$(rand)"
export POSTGRES_PASSWORD SPIRE_DB_PASSWORD SECRETS_COOKIE SECRETS_CIPHER SECRETS_SYSTEM

docker network create "$NET" >/dev/null
docker run -d --name "$TAG-pg" --network "$NET" --network-alias pg -e POSTGRES_PASSWORD "$PG_IMAGE" >/dev/null
wait_for 60 docker exec "$TAG-pg" pg_isready -U postgres -h 127.0.0.1 || die "postgres did not become ready"
for db in spire kratos hydra; do
    wait_for 30 docker exec -u postgres "$TAG-pg" psql -q -U postgres -c "CREATE DATABASE $db" \
        || die "could not create the $db database"
done
docker run -d --name "$TAG-server" --network "$NET" --network-alias spire-server -e SPIRE_DB_PASSWORD \
    -v "$WORK/server:/run/spire/config:ro" --tmpfs /opt/spire/data/server:uid=1000,gid=1000,mode=0700 \
    "$SERVER_IMAGE" -config /run/spire/config/server.conf -expandEnv >/dev/null
wait_for 90 docker exec "$TAG-server" /opt/spire/bin/spire-server healthcheck -socketPath "$SERVER_SOCK" \
    || die "spire-server did not become healthy"
srv bundle show > "$WORK/agent/bundle.pem"
chmod 0644 "$WORK/agent/bundle.pem"
cp "$WORK/agent/bundle.pem" "$WORK/bundle.pem"
TOKEN="$(srv token generate -spiffeID "spiffe://$TD/node/probe" | sed -n 's/^Token: //p')"
[ -n "$TOKEN" ] || die "spire-server issued no join token"
# The unix workload attestor reads each caller's uid from /proc, so the agent
# shares the host's process namespace.
docker run -d --name "$TAG-agent" --network "$NET" --pid host --user 0 \
    -v "$WORK/agent:/run/spire/config:ro" -v "$WORK/sock:$AGENT_SOCK_DIR" --tmpfs /opt/spire/data/agent \
    -v "$WORK/svid-kratos:/out/kratos" -v "$WORK/svid-hydra:/out/hydra" \
    -v "$WORK/svid-traefik:/out/traefik" -v "$WORK/svid-other:/out/other" \
    "$AGENT_IMAGE" -config /run/spire/config/agent.conf -joinToken "$TOKEN" >/dev/null
wait_for 60 test -S "$WORK/sock/agent.sock" || die "spire-agent opened no Workload API socket"
entry() { # <spiffe id> <uid> [dns name]
    dns=""; [ -z "${3:-}" ] || dns="-dns $3"
    # shellcheck disable=SC2086
    srv entry create -parentID "spiffe://$TD/spire/agent/join_token/$TOKEN" -spiffeID "$1" \
        -selector "unix:uid:$2" -x509SVIDTTL 3600 $dns >/dev/null || die "entry create $1 failed"
}
entry "$KRATOS_ID" 1001 kratos
entry "$HYDRA_ID" 1002 hydra
entry "$OTHER_ID" 4242
entry "$TRAEFIK_ID" 0
fetch() { # <uid> <out dir name>
    docker exec -u "$1" "$TAG-agent" /opt/spire/bin/spire-agent api fetch x509 \
        -socketPath "$AGENT_SOCK_DIR/agent.sock" -write "/out/$2" >/dev/null 2>&1
}
wait_for 60 fetch 1001 kratos || die "no SVID for Kratos"
wait_for 30 fetch 1002 hydra || die "no SVID for Hydra"
wait_for 30 fetch 4242 other || die "no SVID for the other identity"
wait_for 30 fetch 0 traefik || die "no SVID for the Traefik identity"
# spire-agent writes svid.0.pem, svid.0.key and bundle.0.pem, the key at 0600
# for the fetching uid; the images and openssl here read them as other users.
docker run --rm --user 0 -v "$WORK:/w" --entrypoint sh "$PG_IMAGE" -c 'chmod 0644 /w/svid-*/*' \
    || die "could not make the fetched SVIDs readable"
# Kratos and Hydra read the file names their spiffe-helper sidecars write.
for pair in "svid-kratos kratos" "svid-hydra hydra" "svid-other other"; do
    set -- $pair
    cp "$WORK/$1/svid.0.pem" "$WORK/$2/svid.pem"
    cp "$WORK/$1/svid.0.key" "$WORK/$2/svid-key.pem"
    cp "$WORK/$1/bundle.0.pem" "$WORK/$2/bundle.pem"
done
chmod 0644 "$WORK"/kratos/* "$WORK"/hydra/* "$WORK"/other/*

# --- Kratos and Hydra ----------------------------------------------------------
KRATOS_DSN="postgres://postgres:${POSTGRES_PASSWORD}@pg:5432/kratos?sslmode=disable"
HYDRA_DSN="postgres://postgres:${POSTGRES_PASSWORD}@pg:5432/hydra?sslmode=disable"
# The DSN reaches each container from this script's environment by name, never
# on a command line.
ory_run() { # <image> <dsn> <docker args...> -- <command...>
    image="$1"; dsn="$2"; shift 2
    args=(); while [ "$#" -gt 0 ] && [ "$1" != -- ]; do args+=("$1"); shift; done; shift
    DSN="$dsn" docker run "${args[@]}" --network "$NET" -e DSN -e SECRETS_COOKIE -e SECRETS_CIPHER -e SECRETS_SYSTEM \
        -v "$WORK/ory:/etc/config:ro" "$image" "$@"
}
ory_run "$KRATOS_IMAGE" "$KRATOS_DSN" --rm -- migrate -c /etc/config/kratos.yaml sql -e --yes >/dev/null 2>&1 \
    || die "kratos migrate failed"
ory_run "$HYDRA_IMAGE" "$HYDRA_DSN" --rm -- migrate -c /etc/config/hydra.yaml sql -e --yes >/dev/null 2>&1 \
    || die "hydra migrate failed"

ready() { # <container> <port> <path>: the listener answers <path> to Traefik's SVID
    p="$(port_of "$1" "$2")"; [ -n "$p" ] || return 1
    curl -sfk --cert "$WORK/svid-traefik/svid.0.pem" --key "$WORK/svid-traefik/svid.0.key" "https://127.0.0.1:$p$3"
}
start_ory() { # <kratos svid dir> <hydra svid dir>: each program with its own SVID files
    if [ -z "$CONTROL" ]; then
        k_auth=(-e GOAT_TLS_CLIENT_CA_FILE=/etc/goat-svid/bundle.pem -e "GOAT_TLS_CLIENT_SPIFFE_IDS=$KRATOS_CLIENTS")
        h_auth=(-e GOAT_TLS_CLIENT_CA_FILE=/etc/goat-svid/bundle.pem -e "GOAT_TLS_CLIENT_SPIFFE_IDS=$HYDRA_CLIENTS")
    else
        k_auth=(-e GOAT_PROBE_CONTROL=no-client-auth); h_auth=("${k_auth[@]}")
    fi
    ory_run "$KRATOS_IMAGE" "$KRATOS_DSN" -d --name "$TAG-kratos" --network-alias kratos-real \
        -p 127.0.0.1::4433 -v "$WORK/$1:/etc/goat-svid:ro" "${k_auth[@]}" -- serve -c /etc/config/kratos.yaml >/dev/null
    ory_run "$HYDRA_IMAGE" "$HYDRA_DSN" -d --name "$TAG-hydra" --network-alias hydra-real \
        -p 127.0.0.1::4444 -v "$WORK/$2:/etc/goat-svid:ro" "${h_auth[@]}" -- serve -c /etc/config/hydra.yaml all >/dev/null
    wait_for 90 ready "$TAG-kratos" 4433 /health/ready && wait_for 90 ready "$TAG-hydra" 4444 /health/ready
}
start_ory kratos hydra || die "Kratos or Hydra did not become ready"
KP="$(port_of "$TAG-kratos" 4433)"
HP="$(port_of "$TAG-hydra" 4444)"
# hoptap answers for kratos and hydra, the names Traefik dials, and relays to
# each listener unchanged.
docker run -d --name "$TAG-tap-kratos" --network "$NET" --network-alias kratos -v "$WORK/bin:/b:ro" \
    "$GO_IMAGE" /b/hoptap -listen :4433 -to kratos-real:4433 >/dev/null
docker run -d --name "$TAG-tap-hydra" --network "$NET" --network-alias hydra -v "$WORK/bin:/b:ro" \
    "$GO_IMAGE" /b/hoptap -listen :4444 -to hydra-real:4444 >/dev/null
docker run -d --name "$TAG-traefik" --network "$NET" -p 127.0.0.1::80 \
    -v "$WORK/traefik:/etc/traefik/dynamic:ro" -v "$WORK/sock:$AGENT_SOCK_DIR:ro" \
    "$TRAEFIK_IMAGE" --providers.file.directory=/etc/traefik/dynamic --entrypoints.web.address=:80 \
    --spiffe.workloadAPIAddr="unix://$AGENT_SOCK_DIR/agent.sock" --log.level=INFO >/dev/null
OP="$(port_of "$TAG-traefik" 80)"
[ -n "$OP" ] || die "Traefik did not start (no published port)"
wait_for 60 curl -sf -H "Host: $KRATOS_HOST" "http://127.0.0.1:$OP/health/ready" || true

# --- per listener ----------------------------------------------------------------
request() { # <host> <path>: "<status> <body>"
    curl -s -o "$WORK/body" -w '%{http_code}' -H "Host: $1" "http://127.0.0.1:$OP$2" || true
    printf ' %s\n' "$(head -c 300 "$WORK/body" 2>/dev/null | tr -d '\r\n')"
}
tls() { # <port> <svid dir or none> <openssl s_client args...>: "ok <cipher> <group>", "refused <alert>" or "noalert <error>"
    # In TLS 1.3 the server checks the client certificate after the client's
    # Finished, so a refusal arrives as an alert in place of the first reply:
    # a connection counts as accepted only when an HTTP status line comes back.
    port="$1"; dir="$2"; shift 2
    if [ "$dir" = none ]; then cert=""; else cert="-cert $WORK/$dir/svid.0.pem -key $WORK/$dir/svid.0.key"; fi
    # shellcheck disable=SC2086
    out="$(printf 'GET /health/alive HTTP/1.0\r\nHost: localhost\r\n\r\n' \
        | openssl s_client -connect "127.0.0.1:$port" -CAfile "$WORK/bundle.pem" -verify_return_error -ign_eof \
        $cert "$@" 2>&1 || true)"
    if printf '%s\n' "$out" | grep -q 'Verify return code: 0 (ok)' \
        && printf '%s\n' "$out" | grep -q -E 'HTTP/1\.[01] [0-9]{3}'; then
        printf 'ok %s\n' "$(printf '%s\n' "$out" | sed -n 's/.*Cipher is \([A-Z0-9_-]*\).*/\1/p' | grep -v '^0000$' | head -1)"
    elif printf '%s\n' "$out" | grep -q -E 'alert [a-z ]+|alert number [0-9]+'; then
        printf 'refused %s\n' "$(printf '%s\n' "$out" | grep -o -E 'alert [a-z ]+|alert number [0-9]+' | sort -u | tr '\n' ' ' | sed 's/ $//')"
    else
        printf 'noalert %s\n' "$(printf '%s\n' "$out" | grep -i -m1 -E 'error|refused|errno' || echo 'no alert')"
    fi
}
server_id() { # <port>: the URI SAN of the certificate the listener presents
    printf '' | openssl s_client -connect "127.0.0.1:$1" -cert "$WORK/svid-traefik/svid.0.pem" \
        -key "$WORK/svid-traefik/svid.0.key" -tls1_3 -groups P-256 2>/dev/null \
        | openssl x509 -noout -ext subjectAltName 2>/dev/null | grep -o 'URI:spiffe://[^, ]*' | sed 's/^URI://' | head -1
}
tap_of() { docker logs "$TAG-tap-$1" 2>/dev/null | grep '"tls":true' | tail -1 || true; }
field() { printf '%s' "$2" | sed -n "s/.*\"$1\":\"\\([^\"]*\\)\".*/\\1/p"; }

GROUPS_ALL=""
listener() { # <k|h> <name> <container> <port> <published port> <spiffe id> <host> <path> <expected body fragment> <godebug>
    k="$1"; name="$2"; ctr="$3"; port="$4"; pub="$5"; id="$6"; host="$7"; path="$8"; want="$9"; godebug="${10}"
    bin="$WORK/$name.bin"
    docker cp -q "$ctr:/usr/bin/$name" "$bin" 2>/dev/null || true
    if [ -s "$bin" ] && grep -a -q -F "$(printf '\tGOFIPS140=%s' "$MODULE")" "$bin"; then
        pass "module: om-${k}1 the $name binary is built with GOFIPS140=$MODULE"
    else
        fail "module: om-${k}1 the $name binary does not carry GOFIPS140=$MODULE"
    fi
    rm -f "$bin"
    if docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$ctr" | grep -qx "GODEBUG=$godebug"; then
        pass "module: om-${k}2 $name runs with GODEBUG=$godebug"
    else
        fail "module: om-${k}2 $name does not run with GODEBUG=$godebug"
    fi

    got="$(request "$host" "$path")"
    case "$got" in
        "200 "*"$want"*) pass "approved: om-${k}3 a request through Traefik reaches $name's public listener ($path, HTTP 200)" ;;
        *) fail "approved: om-${k}3 a request through Traefik did not reach $name ($got)" ;;
    esac
    tap="$(tap_of "$name")"
    case "$(field version "$tap") $(field cipher "$tap")" in
        "TLS 1.3 TLS_AES_"*"_GCM_"*) pass "approved: om-${k}4 the hop carried $(field version "$tap") $(field cipher "$tap")" ;;
        *) fail "approved: om-${k}4 the hop carried no TLS 1.3 AES-GCM handshake (${tap:-no TLS connection})" ;;
    esac
    got="$(tls "$pub" svid-traefik -tls1_3 -ciphersuites TLS_AES_256_GCM_SHA384 -groups P-256)"
    sid="$(server_id "$pub")"
    [ "$sid" = "$id" ] || got="$got; listener presents ${sid:-no SPIFFE ID}, expected $id"
    case "$got" in
        "ok TLS_AES_256_GCM_SHA384") pass "approved: om-${k}5 $name's $port: TLS 1.3 TLS_AES_256_GCM_SHA384 over P-256 with Traefik's SVID, $name's SVID ($id) verified against the SPIRE bundle" ;;
        *) fail "approved: om-${k}5 $name's $port did not complete TLS 1.3 AES-256-GCM over P-256 with Traefik's SVID ($got)" ;;
    esac

    refused() { # <n> <description> <svid dir> <openssl args...>
        n="$1"; what="$2"; dir="$3"; shift 3
        got="$(tls "$pub" "$dir" "$@")"
        case "$got" in
            refused*) pass "refused: om-${k}$n $name's $port: $what (${got#refused })" ;;
            *) fail "refused: om-${k}$n $name's $port: $what was not refused with an alert ($got)" ;;
        esac
    }
    refused 6 "no client certificate" none -tls1_3 -ciphersuites TLS_AES_256_GCM_SHA384 -groups P-256
    refused 7 "a valid SVID that is not listed ($OTHER_ID)" svid-other -tls1_3 -ciphersuites TLS_AES_256_GCM_SHA384 -groups P-256
    refused 8 "TLS 1.3 ChaCha20-Poly1305 only" svid-traefik -tls1_3 -ciphersuites TLS_CHACHA20_POLY1305_SHA256 -groups P-256
    refused 9 "TLS 1.2 ChaCha20-Poly1305 only" svid-traefik -tls1_2 -cipher ECDHE-ECDSA-CHACHA20-POLY1305
    refused 10 "X25519 only" svid-traefik -tls1_3 -ciphersuites TLS_AES_256_GCM_SHA384 -groups X25519

    out="$(docker run --rm --network "$NET" -v "$WORK/bin:/b:ro" -v "$WORK/svid-traefik:/svid:ro" \
        -e GODEBUG=fips140=only -e ID="$id" -e TARGET="$name-real:$port" "$GO_IMAGE" sh -c '
            for offer in X25519MLKEM768 SecP256r1MLKEM768,CurveP256; do
                printf "%s " "$offer"
                /b/tlsgroup -bundle /svid/bundle.0.pem -id "$ID" -cert /svid/svid.0.pem -key /svid/svid.0.key \
                    -groups "$offer" "$TARGET"
            done' 2>&1)" || true
    GROUPS_ALL="$GROUPS_ALL
$name: $out"
    group_of() { printf '%s\n' "$out" | awk -v o="$1" '$1 == o { $1 = ""; sub(/^ /, ""); print; exit }'; }
    got="$(group_of X25519MLKEM768)"
    case "$got" in
        error*) pass "refused: om-${k}11 $name's $port: a FIPS client offering only X25519MLKEM768 is refused (${got#error })" ;;
        *) fail "refused: om-${k}11 $name's $port: a FIPS client offering only X25519MLKEM768 ended on '${got}', expected refused" ;;
    esac

    hrr="$(printf '%s' "$tap" | sed -n 's/.*"hrr":\([a-z]*\).*/\1/p')"
    offered="$(printf '%s' "$tap" | sed -n 's/.*"offered":\[\([^]]*\)\].*/\1/p' | tr -d '"')"
    if [ "$(field group "$tap")" = SecP256r1MLKEM768 ] && [ "$hrr" = true ]; then
        pass "group: om-${k}13 Traefik's handshake with $name ended on SecP256r1MLKEM768 after one HelloRetryRequest (offered $offered)"
    else
        fail "group: om-${k}13 Traefik's handshake with $name ended on '$(field group "$tap")' (hrr ${hrr:-?}, offered ${offered:-?})"
    fi
    got="$(group_of SecP256r1MLKEM768,CurveP256)"
    [ "$got" = SecP256r1MLKEM768 ] \
        && pass "group: om-${k}14 a FIPS client offering SecP256r1MLKEM768 first ends on it at $name's $port" \
        || fail "group: om-${k}14 a FIPS client offering SecP256r1MLKEM768 first ended on '${got}' at $name's $port"
}
listener k kratos "$TAG-kratos" 4433 "$KP" "$KRATOS_ID" "$KRATOS_HOST" /health/ready '"status":"ok"' fips140=only
listener h hydra "$TAG-hydra" 4444 "$HP" "$HYDRA_ID" "$HYDRA_HOST" /.well-known/openid-configuration \
    "\"issuer\":\"https://$HYDRA_HOST/\"" fips140=on

# --- both front doors' files in one directory ----------------------------------
if [ "$TEMPLATE" = both ]; then
    lan_route() { # <k|h> <name> <host> <path> <expected body fragment>
        got="$(request "$3" "$4")"
        case "$got" in
            "200 "*"$5"*) pass "both: om-${1}15 a request through the LAN file's router ($3) reaches $2's public listener ($4, HTTP 200)" ;;
            *) fail "both: om-${1}15 a request through the LAN file's router ($3) did not reach $2 ($got)" ;;
        esac
    }
    lan_route k kratos "lan-$KRATOS_HOST" /health/ready '"status":"ok"'
    lan_route h hydra "lan-$HYDRA_HOST" /.well-known/openid-configuration "\"issuer\":\"https://$HYDRA_HOST/\""
    tlog="$(docker logs "$TAG-traefik" 2>&1)"
    skipped=""
    for t in spiffe-kratos spiffe-hydra; do
        printf '%s\n' "$tlog" | grep 'already configured, skipping' | grep -q "$t" && skipped="$skipped $t"
    done
    if [ "$skipped" = " spiffe-kratos spiffe-hydra" ]; then
        pass "both: om-d1 Traefik skips the second file's spiffe-kratos and spiffe-hydra as already configured"
    else
        fail "both: om-d1 Traefik did not log both transports as already configured (skipped:${skipped:- none})"
    fi
    printf '%s\n' "$tlog" | grep -E 'already configured|defined multiple times' | sed 's/^/traefik-log: /' | head -6 || true
    twice="$(printf '%s\n' "$tlog" | grep 'defined multiple times' | head -3 || true)"
    [ -z "$twice" ] \
        && pass "both: om-d2 Traefik logs no resource defined twice with different configurations" \
        || fail "both: om-d2 Traefik logged a resource defined twice with different configurations: $twice"
fi

# --- refused at Traefik: both listeners with another SPIFFE ID -----------------
docker rm -f "$TAG-kratos" "$TAG-hydra" >/dev/null
start_ory other other || die "Kratos or Hydra with the other SVID did not start"
routes="k:12:$KRATOS_HOST:/health/ready:kratos h:12:$HYDRA_HOST:/.well-known/openid-configuration:hydra"
[ "$TEMPLATE" = both ] && routes="$routes k:16:lan-$KRATOS_HOST:/health/ready:kratos h:16:lan-$HYDRA_HOST:/.well-known/openid-configuration:hydra"
for route in $routes; do
    oldifs="$IFS"; IFS=:; set -- $route; IFS="$oldifs"
    got="$(request "$3" "$4")"
    case "$got" in
        50[0-9]*) pass "refused: om-${1}$2 Traefik refuses $5 presenting $OTHER_ID on Host $3 (HTTP ${got%% *})" ;;
        *) fail "refused: om-${1}$2 Traefik accepted $5 presenting $OTHER_ID on Host $3 ($got)" ;;
    esac
done

if [ "$FAILS" -ne 0 ]; then
    echo "--- FIPS client output"
    printf '%s\n' "$GROUPS_ALL" | tail -10
fi
[ "$FAILS" -eq 0 ] || exit 1
