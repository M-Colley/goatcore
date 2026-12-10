#!/usr/bin/env bash
# The relay-health public Traefik at TLS 1.3 with AES-GCM only
# (docs/design/validated-encryption-every-hop.md section 1 row 7), with the
# machine clients that post to it.
#
# Renders roles/relay-health/templates/relay-health-traefik-dynamic.yml.j2
# (ops/ansible/tests/frontdoor-tls/render.py relay-health --lab: a throwaway
# certificate, every service to a stub that answers 200) and serves it from the
# Traefik image under test on :443, under the names relay-health and ntfy.
#
# Checks, each printed PASS or FAIL:
#   tls-1   TLS 1.3 AES-256-GCM answered (openssl, P-256)
#   tls-2   TLS 1.2 (ECDHE-ECDSA-AES256-GCM-SHA384) refused
#   tls-3   TLS 1.2 ChaCha20 (ECDHE-ECDSA-CHACHA20-POLY1305) refused
#   tls-4   TLS 1.3 offering only TLS_CHACHA20_POLY1305_SHA256: refused with
#           --fips; on the upstream image Go serves it whatever the option set
#           says, so the check expects it accepted and says so
#   cli-1   curl on Ubuntu 22.04 posts to an ingest (host-net-publish.sh,
#           metrics-publish.sh, zenoh-health-probe.sh, canary-publish.sh)
#   cli-2   python3 on Ubuntu 22.04 posts as relay-peer-names.py does
#   cli-3   curl on Ubuntu 24.04 posts to an ingest
#   cli-4   python3 on Ubuntu 24.04 posts as relay-peer-names.py does
#   cli-5   curlimages/curl posts as relay-health-allowlist-publish.sh does
#   cli-6   relay-probe publish: the hairpin post (127.0.0.1:443 with the
#           ingest name as SNI) and the direct second post both get 200
#   cli-7   curl on Ubuntu 24.04 reaches ntfy
# Each client check needs HTTP 200 and reports the protocol and cipher it
# negotiated. The ntfy phone apps (Android 10 or later, iOS 12.2 or later: TLS
# 1.3) and the dashboard's browsers are not run here.
#
# Usage:
#   relay-health-tls13-probe.sh [--fips] [--template FILE] [traefik-image]
#     --fips       the image is the validated build (goat-traefik-fips)
#     --template   render this copy of relay-health-traefik-dynamic.yml.j2
#                  instead (a control run renders main's)
#   The image defaults to traefik_image in ../defaults/main.yml.
# Needs: docker, python3 with PyYAML, ansible-playbook. Runs on bash 3.2.
# Exits 0 only when every check passes.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
ANSIBLE="$(cd "$HERE/../../.." && pwd)"
OPS="$(cd "$ANSIBLE/.." && pwd)"
FIPS=0
TEMPLATE=""
TRAEFIK_IMAGE=""
while [ $# -gt 0 ]; do
  case "$1" in
    --fips) FIPS=1; shift ;;
    --template) TEMPLATE="$2"; shift 2 ;;
    -h|--help) sed -n '2,38p' "$0"; exit 0 ;;
    *) TRAEFIK_IMAGE="$1"; shift ;;
  esac
done
pin() { sed -n "s/^$1: *\"\\(.*\\)\"\$/\\1/p" "$2"; }
[ -n "$TRAEFIK_IMAGE" ] || TRAEFIK_IMAGE="$(pin traefik_image "$HERE/../defaults/main.yml")"
[ -n "$TRAEFIK_IMAGE" ] || { echo "relay-health-tls13-probe: no Traefik image" >&2; exit 2; }
STUB_IMAGE="${STUB_IMAGE:-$(sed -n 's/.*RELAY_HEALTH_NGINX_IMAGE:-\([^}]*\)}.*/\1/p' "$OPS/compose/relay-health-standalone/docker-compose.yml")}"
[ -n "$STUB_IMAGE" ] || { echo "relay-health-tls13-probe: stub image not found" >&2; exit 2; }
TOOLS_IMAGE="${TOOLS_IMAGE:-golang:1.26.11-bookworm@sha256:dc40a13b61304647ed7e5d581d246b86413dfc29d63c6d018310feb93cd98fc0}"
UBUNTU_2204="${UBUNTU_2204:-ubuntu:22.04@sha256:b000e69a50ff940390233025e7a337fb8469b509e2334fa4d018ac30f3e18cdb}"
UBUNTU_2404="${UBUNTU_2404:-ubuntu:24.04@sha256:168a88cc61bdd95c8f871e3903d4e0a525e340c2b28a70dadd6d1503ecc7c391}"
CURL_IMAGE="${CURL_IMAGE:-curlimages/curl:latest@sha256:3fb7e13e5d179a845c97d78204f3f1064d1907037f26a3ebf91710571151fd93}"
HOLD_S="${HOLD_S:-2}"

RH="$(python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); import render; print(render.RELAY_HEALTH_FQDN)' "$ANSIBLE/tests/frontdoor-tls")"
NTFY="$(python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); import render; print(render.NTFY_FQDN)' "$ANSIBLE/tests/frontdoor-tls")"
ID="rhtls-$$"
NET="$ID-net"
WORK="$(mktemp -d)"
cleanup() {
  docker rm -f "$ID-traefik" "$ID-stub" >/dev/null 2>&1 || true
  docker network rm "$NET" >/dev/null 2>&1 || true
  docker run --rm -v "$WORK:/w" "$TOOLS_IMAGE" rm -rf /w/certs /w/bin /w/gocache >/dev/null 2>&1 || true
  rm -rf "$WORK"
}
trap cleanup EXIT

pass=0 fail=0
ok()  { echo "PASS $1"; pass=$((pass+1)); }
bad() { echo "FAIL $1"; fail=$((fail+1)); }
tools() { docker run --rm --network "$NET" -v "$WORK:/w" -w /w "$TOOLS_IMAGE" "$@"; }

echo "[relay-health-tls13-probe] traefik $TRAEFIK_IMAGE (fips=$FIPS)"
echo "[relay-health-tls13-probe] stub    $STUB_IMAGE"

# --- rendered configuration -------------------------------------------------
if [ -n "$TEMPLATE" ]; then
  python3 "$ANSIBLE/tests/frontdoor-tls/render.py" relay-health --lab --template "$TEMPLATE" "$WORK/dynamic.yml"
else
  python3 "$ANSIBLE/tests/frontdoor-tls/render.py" relay-health --lab "$WORK/dynamic.yml"
fi
echo "[relay-health-tls13-probe] TLS served:"
sed -n '/^tls:/,$p' "$WORK/dynamic.yml" | sed 's/^/    /'
printf 'server { listen 80; location / { return 200 "ok\\n"; } }\n' > "$WORK/stub.conf"

docker network create "$NET" >/dev/null

# --- certificates (EC P-256): a throwaway CA and Traefik's certificate -------
cat > "$WORK/certs.sh" <<'EOF'
set -eu
mkdir -p certs && cd certs
openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 2 \
  -subj "/CN=relay-health probe CA" -keyout ca-key.pem -out ca.pem 2>/dev/null
openssl req -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -subj "/CN=$RH" \
  -keyout traefik-key.pem -out traefik.csr 2>/dev/null
printf 'subjectAltName=DNS:%s,DNS:%s\nextendedKeyUsage=serverAuth\n' "$RH" "$NTFY" > traefik.ext
openssl x509 -req -in traefik.csr -CA ca.pem -CAkey ca-key.pem -CAcreateserial -days 2 \
  -extfile traefik.ext -out traefik.pem 2>/dev/null
chmod a+r ./*.pem
EOF
tools env RH="$RH" NTFY="$NTFY" sh /w/certs.sh

docker run -d --name "$ID-stub" --network "$NET" --network-alias stub \
  -v "$WORK/stub.conf:/etc/nginx/conf.d/default.conf:ro" "$STUB_IMAGE" >/dev/null
docker run -d --name "$ID-traefik" --network "$NET" --network-alias "$RH" --network-alias "$NTFY" \
  -v "$WORK/dynamic.yml:/dyn/dynamic.yml:ro" -v "$WORK/certs:/certs:ro" \
  "$TRAEFIK_IMAGE" \
  --entrypoints.websecure.address=:443 --providers.file.filename=/dyn/dynamic.yml --log.level=DEBUG >/dev/null

# --- TLS checks from the tools image (openssl 3) ----------------------------
#   http SNI PATH OPENSSL-ARGS...  -> the HTTP status line, or nothing
#   alert SNI OPENSSL-ARGS...      -> the alert openssl reports, if any
http() {
  sni="$1" path="$2"; shift 2
  tools sh -c "(printf 'GET $path HTTP/1.1\r\nHost: $sni\r\nConnection: close\r\n\r\n'; sleep $HOLD_S) \
    | timeout $((HOLD_S + 10)) openssl s_client -connect $RH:443 -servername $sni \
        -CAfile certs/ca.pem -quiet $* 2>/dev/null | grep -m1 '^HTTP/1\.[01] [0-9]' | tr -d '\r'" || true
}
alert() {
  sni="$1"; shift
  tools sh -c "timeout 10 openssl s_client -connect $RH:443 -servername $sni -CAfile certs/ca.pem $* </dev/null 2>&1" \
    | grep -oE 'alert [a-z ]+|alert number [0-9]+|no protocols available|no ciphers available' | head -1 || true
}

up=0
for _ in $(seq 1 30); do
  if [ -n "$(http "$RH" / -tls1_3)" ]; then up=1; break; fi
  sleep 1
done
if [ "$up" != 1 ]; then
  echo "relay-health-tls13-probe: setup failed: Traefik did not answer TLS 1.3 on :443 in 30 s" >&2
  docker logs "$ID-traefik" 2>&1 | tail -30 >&2
  exit 1
fi

got="$(http "$RH" / -tls1_3 -ciphersuites TLS_AES_256_GCM_SHA384 -groups P-256)"
[ -n "$got" ] && ok "tls-1 TLS 1.3 AES-256-GCM answered ($got)" || bad "tls-1 TLS 1.3 AES-256-GCM not answered"
got="$(http "$RH" / -tls1_2 -cipher ECDHE-ECDSA-AES256-GCM-SHA384)"
[ -z "$got" ] && ok "tls-2 TLS 1.2 refused ($(alert "$RH" -tls1_2 -cipher ECDHE-ECDSA-AES256-GCM-SHA384))" \
  || bad "tls-2 TLS 1.2 accepted ($got)"
got="$(http "$RH" / -tls1_2 -cipher ECDHE-ECDSA-CHACHA20-POLY1305)"
[ -z "$got" ] && ok "tls-3 TLS 1.2 ChaCha20 refused ($(alert "$RH" -tls1_2 -cipher ECDHE-ECDSA-CHACHA20-POLY1305))" \
  || bad "tls-3 TLS 1.2 ChaCha20 accepted ($got)"
got="$(http "$RH" / -tls1_3 -ciphersuites TLS_CHACHA20_POLY1305_SHA256 -groups P-256)"
if [ "$FIPS" = 1 ]; then
  [ -z "$got" ] && ok "tls-4 TLS 1.3 ChaCha20 refused (validated build; $(alert "$RH" -tls1_3 -ciphersuites TLS_CHACHA20_POLY1305_SHA256))" \
    || bad "tls-4 TLS 1.3 ChaCha20 accepted ($got)"
else
  [ -n "$got" ] && ok "tls-4 TLS 1.3 ChaCha20 accepted, as Go serves it on the upstream image (the validated build refuses it)" \
    || bad "tls-4 TLS 1.3 ChaCha20 refused on the upstream image: run with --fips if this is the validated build"
fi

# --- the machine clients ----------------------------------------------------
# Ubuntu: curl and python3 as installed from the release's archive, the probe
# CA added to the system store. Each prints "curl <code> <protocol> <cipher>"
# and "python <status> <protocol> <cipher>".
cat > "$WORK/ubuntu.sh" <<'EOF'
set -u
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq >/dev/null 2>&1 && apt-get install -y -qq --no-install-recommends curl python3 ca-certificates >/dev/null 2>&1 \
  || { echo "setup apt failed"; exit 0; }
cp /w/certs/ca.pem /usr/local/share/ca-certificates/probe-ca.crt && update-ca-certificates >/dev/null 2>&1
url="https://$RH/host-net-ingest/probe"
out="$(curl -sS -v -m 10 -o /dev/null -w 'code=%{http_code}\n' -X POST \
  -H 'Authorization: Bearer probe' -H 'Content-Type: application/json' --data-binary '{}' "$url" 2>&1)"
code="$(printf '%s\n' "$out" | sed -n 's/^code=//p')"
neg="$(printf '%s\n' "$out" | sed -n 's/.*SSL connection using \([^ ]*\) \/ \([^ ]*\).*/\1 \2/p' | head -1)"
echo "curl ${code:-000} ${neg:-none} $(curl --version | head -1 | cut -d' ' -f1-2,5)"
out="$(curl -sS -v -m 10 -o /dev/null -w 'code=%{http_code}\n' "https://$NTFY/" 2>&1)"
code="$(printf '%s\n' "$out" | sed -n 's/^code=//p')"
neg="$(printf '%s\n' "$out" | sed -n 's/.*SSL connection using \([^ ]*\) \/ \([^ ]*\).*/\1 \2/p' | head -1)"
echo "ntfy ${code:-000} ${neg:-none}"
python3 - "$RH" <<'PY'
import http.client, ssl, sys, platform
host = sys.argv[1]
# relay-peer-names.py posts with urllib.request.urlopen: the default context.
conn = http.client.HTTPSConnection(host, 443, timeout=20, context=ssl.create_default_context())
try:
    conn.request("POST", "/relay-metrics-ingest/peer-names", body=b"{}",
                 headers={"Authorization": "Bearer probe", "Content-Type": "application/json"})
    r = conn.getresponse()
    print("python", r.status, conn.sock.version(), conn.sock.cipher()[0], "python" + platform.python_version(), ssl.OPENSSL_VERSION.replace(" ", "-"))
except Exception as e:
    print("python 000 error", type(e).__name__, str(e).replace("\n", " ")[:120])
PY
EOF

ubuntu() { # image -> its result lines
  docker run --rm --network "$NET" -v "$WORK:/w:ro" -e RH="$RH" -e NTFY="$NTFY" "$1" bash /w/ubuntu.sh 2>&1 || true
}
judge() { # check-id what "tool code protocol cipher versions..."
  code="$(echo "$3" | awk '{print $2}')" proto="$(echo "$3" | awk '{print $3}')"
  if [ "$code" = 200 ] && [ "$proto" = TLSv1.3 ]; then
    ok "$1 $2: HTTP 200 ($3)"
  else
    bad "$1 $2: ${3:-no result}"
  fi
}
n=1
for img in "$UBUNTU_2204" "$UBUNTU_2404"; do
  rel="$(echo "$img" | sed 's/@.*//')"
  res="$(ubuntu "$img")"
  line="$(printf '%s\n' "$res" | grep '^curl ' | head -1)"
  judge "cli-$n" "curl on $rel posts to an ingest" "$line"; n=$((n+1))
  line="$(printf '%s\n' "$res" | grep '^python ' | head -1)"
  judge "cli-$n" "python3 on $rel posts as relay-peer-names.py does" "$line"; n=$((n+1))
  ntfy_line="$(printf '%s\n' "$res" | grep '^ntfy ' | head -1)"
  printf '%s\n' "$res" | grep -q '^setup apt failed' && echo "    $rel: apt-get failed" >&2
done

# curlimages/curl, as relay-health-allowlist-publish.sh runs it.
out="$(docker run --rm --network "$NET" -v "$WORK/certs/ca.pem:/ca.pem:ro" "$CURL_IMAGE" -sS -v -m 10 \
  --cacert /ca.pem -o /dev/null -w 'code=%{http_code}\n' -X POST -H 'Authorization: Bearer probe' \
  -H 'Content-Type: application/json' --data-binary '{}' "https://$RH/relay-health-allowlist-ingest/probe" 2>&1 || true)"
code="$(printf '%s\n' "$out" | sed -n 's/^code=//p')"
neg="$(printf '%s\n' "$out" | sed -n 's/.*SSL connection using \([^ ]*\) \/ \([^ ]*\).*/\1 \2/p' | head -1)"
judge cli-5 "curlimages/curl posts as relay-health-allowlist-publish.sh does" "curl ${code:-000} ${neg:-none}"

# relay-probe publish, built from ops/relay-probe as its workflow builds it,
# run in Traefik's network namespace so its hairpin dial to 127.0.0.1:443
# reaches Traefik; the direct second post resolves the ingest name.
mkdir -p "$WORK/bin" "$WORK/gocache"
cp -R "$OPS/relay-probe" "$WORK/relay-probe"
if tools sh -c 'cd /w/relay-probe && GOCACHE=/w/gocache CGO_ENABLED=0 go build -trimpath -o /w/bin/relay-probe .' >"$WORK/build.log" 2>&1; then
  out="$(docker run --rm --network "container:$ID-traefik" -v "$WORK:/w:ro" \
    -e SSL_CERT_FILE=/w/certs/ca.pem -e RELAY_NAME=probe -e STATE_DIR=/tmp/rm \
    -e RELAY_METRICS_INGEST_URL="https://$RH/relay-metrics-ingest" -e RELAY_METRICS_BEARER_TOKEN=probe \
    -e RELAY_METRICS_INGEST_URL2="https://$RH/relay-metrics-ingest" \
    "$TOOLS_IMAGE" /w/bin/relay-probe publish 2>&1 || true)"
  hair="$(printf '%s\n' "$out" | grep 'relay-metrics: .* http=' | grep -v direct | sed -n 's/.*http=\([0-9]*\).*/\1/p' | head -1)"
  direct="$(printf '%s\n' "$out" | grep 'relay-metrics: .*(direct' | sed -n 's/.*http=\([0-9]*\).*/\1/p' | head -1)"
  if [ "$hair" = 200 ] && [ "$direct" = 200 ]; then
    ok "cli-6 relay-probe publish: hairpin post HTTP 200, direct post HTTP 200 (Go $(sed -n 's/^go //p' "$OPS/relay-probe/go.mod"), crypto/tls)"
  else
    bad "cli-6 relay-probe publish: hairpin http=${hair:-none} direct http=${direct:-none}"
    printf '%s\n' "$out" | tail -5 | sed 's/^/    relay-probe: /'
  fi
else
  bad "cli-6 relay-probe did not build"
  tail -10 "$WORK/build.log" | sed 's/^/    build: /'
fi

judge cli-7 "curl on Ubuntu 24.04 reaches ntfy" "$(echo "$ntfy_line" | sed 's/^ntfy/curl/')"

echo "[relay-health-tls13-probe] $pass passed, $fail failed"
[ "$fail" = 0 ]
