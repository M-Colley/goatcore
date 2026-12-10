#!/usr/bin/env bash
# The front door's TLS option sets at TLS 1.3 only, without ChaCha20-Poly1305
# (docs/design/validated-encryption-every-hop.md section 1 row 7), with the
# zenoh door's real clients.
#
# Renders traefik-acme/mgmt-dynamic.yml.j2 with the zenoh door on
# (ops/ansible/tests/frontdoor-tls/render.py --lab) and serves its option sets
# from the Traefik image under test:
#
#   default          an HTTP router on the websecure entry point
#   zenoh-door-mtls  the zenoh door's TCP router on the enrollment entry point,
#                    to a zenoh router (zenoh_router_image) serving mutual TLS
#
# The zenoh door's clients are the hosted aggregator's door sidecar (haproxy,
# the federation proxy's pinned image, with door-haproxy.cfg.j2 as the
# consistency-console role renders it) and, inside the outer TLS it opens, a
# zenoh session to the router (a zenohd in client mode with its own
# certificate, as the aggregator's console dials it).
#
# Checks, each printed PASS or FAIL:
#   front-1  TLS 1.3 AES-256-GCM answered
#   front-2  TLS 1.2 (ECDHE-ECDSA-AES256-GCM-SHA384) refused
#   front-3  TLS 1.2 ChaCha20 (ECDHE-ECDSA-CHACHA20-POLY1305) refused
#   front-4  TLS 1.3 offering only TLS_CHACHA20_POLY1305_SHA256: refused with
#            --fips; on the upstream image Go serves it whatever the option
#            set says, so the check expects it accepted and says so
#   door-1   TLS 1.3 AES-256-GCM with the door client certificate accepted
#   door-2   TLS 1.3 without a client certificate refused
#   door-3   TLS 1.2 AES-256-GCM with the client certificate refused
#   door-4   TLS 1.2 ChaCha20 with the client certificate refused
#   door-5   the door sidecar's leg to the front door comes UP (check-ssl
#            handshake with its client certificate)
#   door-6   a zenoh session opens through the sidecar and the front door:
#            the client stays connected and the router names its certificate
#
# Usage:
#   frontdoor-tls13-probe.sh [--fips] [--template FILE] [traefik-image]
#     --fips       the image is the validated build (goat-traefik-fips)
#     --template   render this copy of mgmt-dynamic.yml.j2 instead (a control
#                  run renders main's)
#   The image defaults to traefik_image in ../defaults/main.yml.
# Needs: docker, python3 with PyYAML, ansible-playbook. Runs on bash 3.2.
# Exits 0 only when every check passes.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
ANSIBLE="$(cd "$HERE/../../.." && pwd)"
FIPS=0
TEMPLATE=""
TRAEFIK_IMAGE=""
while [ $# -gt 0 ]; do
  case "$1" in
    --fips) FIPS=1; shift ;;
    --template) TEMPLATE="$2"; shift 2 ;;
    -h|--help) sed -n '2,44p' "$0"; exit 0 ;;
    *) TRAEFIK_IMAGE="$1"; shift ;;
  esac
done
pin() { sed -n "s/^$1: *\"\\(.*\\)\"\$/\\1/p" "$2"; }
[ -n "$TRAEFIK_IMAGE" ] || TRAEFIK_IMAGE="$(pin traefik_image "$HERE/../defaults/main.yml")"
[ -n "$TRAEFIK_IMAGE" ] || { echo "frontdoor-tls13-probe: no Traefik image" >&2; exit 2; }
# ghcr_org as group_vars/all.yml sets it: GHCR_ORG, else the product's own org.
GHCR_ORG="${GHCR_ORG:-$(sed -n "s/^ghcr_org: .* or '\\([^']*\\)'.*/\\1/p" "$ANSIBLE/group_vars/all.yml")}"
ZENOH_IMAGE="${ZENOH_IMAGE:-$(pin zenoh_router_image "$ANSIBLE/roles/goat-zenoh/defaults/main.yml" | sed "s/{{ *ghcr_org *}}/$GHCR_ORG/")}"
HAPROXY_IMAGE="${HAPROXY_IMAGE:-$(sed -n 's/.*FEDERATION_PROXY_IMAGE:-\([^}]*\)}.*/\1/p' "$ANSIBLE/../compose/mgmt-host/docker-compose.yml")}"
TOOLS_IMAGE="${TOOLS_IMAGE:-golang:1.26.11-bookworm@sha256:dc40a13b61304647ed7e5d581d246b86413dfc29d63c6d018310feb93cd98fc0}"
HOLD_S="${HOLD_S:-3}"
for v in ZENOH_IMAGE HAPROXY_IMAGE; do
  eval "x=\$$v"; [ -n "$x" ] || { echo "frontdoor-tls13-probe: $v not found" >&2; exit 2; }
done

DOOR=zenoh-door.zagros.example.org
RELAY=relay-a.zagros.example.org
FRONT=front.zagros.example.org
ID="fdtls-$$"
NET="$ID-net"
WORK="$(mktemp -d)"
cleanup() {
  docker rm -f "$ID-traefik" "$ID-router" "$ID-door" "$ID-client" >/dev/null 2>&1 || true
  docker network rm "$NET" >/dev/null 2>&1 || true
  docker run --rm -v "$WORK:/w" "$TOOLS_IMAGE" rm -rf /w/certs /w/goat >/dev/null 2>&1 || true
  rm -rf "$WORK"
}
trap cleanup EXIT

pass=0 fail=0
ok()  { echo "PASS $1"; pass=$((pass+1)); }
bad() { echo "FAIL $1"; fail=$((fail+1)); }
tools() { docker run --rm --network "$NET" -v "$WORK:/w" -w /w "$TOOLS_IMAGE" "$@"; }

echo "[frontdoor-tls13-probe] traefik $TRAEFIK_IMAGE (fips=$FIPS)"
echo "[frontdoor-tls13-probe] zenoh   $ZENOH_IMAGE"
echo "[frontdoor-tls13-probe] haproxy $HAPROXY_IMAGE"

# --- rendered configuration -------------------------------------------------
if [ -n "$TEMPLATE" ]; then
  python3 "$ANSIBLE/tests/frontdoor-tls/render.py" dynamic --lab --template "$TEMPLATE" "$WORK/dynamic.yml"
else
  python3 "$ANSIBLE/tests/frontdoor-tls/render.py" dynamic --lab "$WORK/dynamic.yml"
fi
python3 "$ANSIBLE/tests/frontdoor-tls/render.py" door-haproxy "$WORK/door-haproxy.cfg"
echo "[frontdoor-tls13-probe] option sets served:"
sed -n '/^tls:/,/^  certificates:/p' "$WORK/dynamic.yml" | sed 's/^/    /'

docker network create "$NET" >/dev/null

# --- certificates (EC P-256) ------------------------------------------------
# door CA: the front door's server certificate and the door client certificate
# (the offline CA in a goatnet). zenoh CA: the router and the zenoh client.
cat > "$WORK/certs.sh" <<'EOF'
set -eu
mkdir -p certs goat/tls certs/zenoh-door
cd certs
ca() { openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 2 \
         -subj "/CN=$1" -keyout "$1-key.pem" -out "$1.pem" 2>/dev/null; }
leaf() { # name ca cn san ext
  openssl req -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -subj "/CN=$3" \
    -keyout "$1-key.pem" -out "$1.csr" 2>/dev/null
  printf 'subjectAltName=%s\nextendedKeyUsage=%s\n' "$4" "$5" > "$1.ext"
  openssl x509 -req -in "$1.csr" -CA "$2.pem" -CAkey "$2-key.pem" -CAcreateserial \
    -days 2 -extfile "$1.ext" -out "$1.pem" 2>/dev/null
}
ca door-ca
ca zenoh-ca
leaf traefik door-ca "$DOOR" "DNS:$DOOR,DNS:$FRONT,DNS:$RELAY" serverAuth
leaf door-client door-ca door-client "DNS:door-client" clientAuth
leaf router zenoh-ca router "DNS:router,DNS:zenoh-door" serverAuth,clientAuth
leaf console zenoh-ca console-probe "DNS:console-probe" clientAuth,serverAuth
cat door-client.pem door-client-key.pem > zenoh-door/client.pem
cp door-ca.pem ../goat/tls/zenoh-door-client-ca.pem
chmod -R a+rX . ../goat
chmod a+r ./*-key.pem zenoh-door/client.pem
EOF
tools env DOOR="$DOOR" FRONT="$FRONT" RELAY="$RELAY" sh /w/certs.sh

# --- the zenoh router (the door's backend) ----------------------------------
cat > "$WORK/router.json5" <<'EOF'
{
  mode: "router",
  listen: { endpoints: ["tls/0.0.0.0:7447"] },
  scouting: { multicast: { enabled: false }, gossip: { enabled: false } },
  transport: { link: { tls: {
    root_ca_certificate: "/certs/zenoh-ca.pem",
    listen_certificate: "/certs/router.pem",
    listen_private_key: "/certs/router-key.pem",
    enable_mtls: true,
  }}},
  access_control: {
    enabled: true,
    default_permission: "deny",
    rules: [{ id: "all", messages: ["put", "delete", "declare_subscriber", "query", "declare_queryable", "reply"],
              flows: ["egress", "ingress"], permission: "allow", key_exprs: ["**"] }],
    subjects: [{ id: "console", cert_common_names: ["console-probe"] }],
    policies: [{ rules: ["all"], subjects: ["console"] }],
  },
}
EOF
cat > "$WORK/client.json5" <<'EOF'
{
  mode: "client",
  connect: { endpoints: ["tls/zenoh-door:17447"] },
  listen: { endpoints: [] },
  scouting: { multicast: { enabled: false }, gossip: { enabled: false } },
  transport: { link: { tls: {
    root_ca_certificate: "/certs/zenoh-ca.pem",
    connect_certificate: "/certs/console.pem",
    connect_private_key: "/certs/console-key.pem",
    enable_mtls: true,
  }}},
}
EOF
docker run -d --name "$ID-router" --network "$NET" --network-alias router \
  -e RUST_LOG="zenoh=info,zenoh::net::routing::interceptor::access_control=trace" \
  -v "$WORK/certs:/certs:ro" -v "$WORK/router.json5:/conf/router.json5:ro" \
  --entrypoint /zenohd "$ZENOH_IMAGE" -c /conf/router.json5 >/dev/null

# --- Traefik with the rendered option sets ----------------------------------
# The door lands on the enrollment entry point; here it listens on :443 so the
# sidecar's rendered relay leg (<relay>:443) reaches it directly.
docker run -d --name "$ID-traefik" --network "$NET" --network-alias "$RELAY" --network-alias "$FRONT" \
  --network-alias "$DOOR" \
  -v "$WORK/dynamic.yml:/dyn/dynamic.yml:ro" -v "$WORK/certs:/certs:ro" -v "$WORK/goat:/goat:ro" \
  "$TRAEFIK_IMAGE" \
  --entrypoints.enrollment.address=:443 --entrypoints.websecure.address=:4443 \
  --providers.file.filename=/dyn/dynamic.yml --log.level=DEBUG >/dev/null

up=0
for _ in $(seq 1 30); do
  if docker logs "$ID-traefik" 2>&1 | grep -q 'zenoh-door'; then up=1; break; fi
  sleep 1
done
sleep 2
[ "$(docker inspect -f '{{.State.Running}}' "$ID-traefik" 2>/dev/null)" = "true" ] || up=0
if [ "$up" != 1 ]; then
  echo "frontdoor-tls13-probe: setup failed: Traefik did not load the rendered file" >&2
  docker logs "$ID-traefik" 2>&1 | tail -30 >&2
  exit 1
fi

# --- TLS checks from the tools image (openssl 3) ----------------------------
# A TLS 1.3 server that wants a client certificate refuses after the client's
# Finished, so each attempt holds the connection HOLD_S seconds and reads.
#   http PORT SNI OPENSSL-ARGS...  -> prints the HTTP status line, or nothing
#   raw  PORT SNI OPENSSL-ARGS...  -> prints the cipher if the session lives
#                                     HOLD_S seconds without an alert
http() {
  port="$1" sni="$2"; shift 2
  tools sh -c "(printf 'GET / HTTP/1.1\r\nHost: $sni\r\nConnection: close\r\n\r\n'; sleep $HOLD_S) \
    | timeout $((HOLD_S + 10)) openssl s_client -connect $RELAY:$port -servername $sni \
        -CAfile certs/door-ca.pem -quiet $* 2>/dev/null | grep -m1 '^HTTP/1\.[01] [0-9]'" || true
}
raw() {
  port="$1" sni="$2"; shift 2
  out="$(tools sh -c "sleep $HOLD_S | timeout $((HOLD_S + 10)) openssl s_client -connect $RELAY:$port \
          -servername $sni -CAfile certs/door-ca.pem $* 2>&1" || true)"
  if printf '%s\n' "$out" | grep -qiE 'alert|errno|handshake failure|Cipher is \(NONE\)|no protocols available'; then
    return 0
  fi
  printf '%s\n' "$out" | sed -n 's/.*Cipher is \([A-Z0-9_-]*\).*/\1/p' | head -1
}
CERT="-cert certs/door-client.pem -key certs/door-client-key.pem"

got="$(http 4443 "$FRONT" -tls1_3 -ciphersuites TLS_AES_256_GCM_SHA384 -groups P-256)"
[ -n "$got" ] && ok "front-1 TLS 1.3 AES-256-GCM answered ($got)" || bad "front-1 TLS 1.3 AES-256-GCM not answered"
got="$(http 4443 "$FRONT" -tls1_2 -cipher ECDHE-ECDSA-AES256-GCM-SHA384)"
[ -z "$got" ] && ok "front-2 TLS 1.2 refused" || bad "front-2 TLS 1.2 accepted ($got)"
got="$(http 4443 "$FRONT" -tls1_2 -cipher ECDHE-ECDSA-CHACHA20-POLY1305)"
[ -z "$got" ] && ok "front-3 TLS 1.2 ChaCha20 refused" || bad "front-3 TLS 1.2 ChaCha20 accepted ($got)"
got="$(http 4443 "$FRONT" -tls1_3 -ciphersuites TLS_CHACHA20_POLY1305_SHA256 -groups P-256)"
if [ "$FIPS" = 1 ]; then
  [ -z "$got" ] && ok "front-4 TLS 1.3 ChaCha20 refused (validated build)" || bad "front-4 TLS 1.3 ChaCha20 accepted ($got)"
else
  [ -n "$got" ] && ok "front-4 TLS 1.3 ChaCha20 accepted, as Go serves it on the upstream image (the validated build refuses it)" \
    || bad "front-4 TLS 1.3 ChaCha20 refused on the upstream image: run with --fips if this is the validated build"
fi

got="$(raw 443 "$DOOR" -tls1_3 -ciphersuites TLS_AES_256_GCM_SHA384 -groups P-256 $CERT)"
[ -n "$got" ] && ok "door-1 TLS 1.3 AES-256-GCM with the client certificate accepted ($got)" || bad "door-1 TLS 1.3 with the client certificate refused"
got="$(raw 443 "$DOOR" -tls1_3 -ciphersuites TLS_AES_256_GCM_SHA384 -groups P-256)"
[ -z "$got" ] && ok "door-2 TLS 1.3 without a client certificate refused" || bad "door-2 TLS 1.3 without a client certificate accepted ($got)"
got="$(raw 443 "$DOOR" -tls1_2 -cipher ECDHE-ECDSA-AES256-GCM-SHA384 $CERT)"
[ -z "$got" ] && ok "door-3 TLS 1.2 with the client certificate refused" || bad "door-3 TLS 1.2 accepted ($got)"
got="$(raw 443 "$DOOR" -tls1_2 -cipher ECDHE-ECDSA-CHACHA20-POLY1305 $CERT)"
[ -z "$got" ] && ok "door-4 TLS 1.2 ChaCha20 with the client certificate refused" || bad "door-4 TLS 1.2 ChaCha20 accepted ($got)"

# --- the door sidecar, as rendered ------------------------------------------
docker run -d --name "$ID-door" --network "$NET" --network-alias zenoh-door \
  -v "$WORK/door-haproxy.cfg:/usr/local/etc/haproxy/haproxy.cfg:ro" \
  -v "$WORK/certs/zenoh-door:/certs/zenoh-door:ro" \
  -v "$WORK/certs/door-ca.pem:/etc/ssl/certs/ca-certificates.crt:ro" \
  "$HAPROXY_IMAGE" >/dev/null
# The rendered leg checks every 5 s and goes DOWN after 3 failures; a leg that
# stays UP logs nothing, so wait out three checks and look for DOWN.
sleep 18
if docker logs "$ID-door" 2>&1 | grep -qE 'Server zenoh-door/[a-z0-9-]+ is DOWN'; then
  bad "door-5 the door sidecar's leg went DOWN: $(docker logs "$ID-door" 2>&1 | grep -m1 'is DOWN')"
elif [ "$(docker inspect -f '{{.State.Running}}' "$ID-door")" = "true" ]; then
  ok "door-5 the door sidecar runs with its leg not DOWN after its health checks (check-ssl with its client certificate)"
else
  bad "door-5 the door sidecar exited: $(docker logs "$ID-door" 2>&1 | tail -3 | tr '\n' ' ')"
fi

# --- a zenoh session through the sidecar and the front door -----------------
docker run -d --name "$ID-client" --network "$NET" -v "$WORK/certs:/certs:ro" \
  -v "$WORK/client.json5:/conf/client.json5:ro" \
  --entrypoint /zenohd "$ZENOH_IMAGE" -c /conf/client.json5 >/dev/null
# A zenohd in client mode that cannot connect exits; one that connects stays up
# and the router logs the certificate name of the session it admits.
alive=1 named=0
for _ in $(seq 1 40); do
  [ "$(docker inspect -f '{{.State.Status}}' "$ID-client" 2>/dev/null || echo gone)" = "exited" ] && { alive=0; break; }
  docker logs "$ID-router" 2>&1 | grep -q 'CertCommonName(console-probe)' && { named=1; break; }
  sleep 1
done
if [ "$alive" = 1 ] && [ "$named" = 1 ]; then
  ok "door-6 a zenoh session opened through the door sidecar and the front door (router names CertCommonName(console-probe))"
else
  bad "door-6 no zenoh session through the door within 40 s (client alive=$alive)"
  docker logs "$ID-client" 2>&1 | tail -5 | sed 's/^/    client: /'
  docker logs "$ID-door" 2>&1 | tail -5 | sed 's/^/    door: /'
fi

echo "[frontdoor-tls13-probe] $pass passed, $fail failed"
[ "$fail" = 0 ]
