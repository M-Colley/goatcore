#!/bin/sh
# smoke-fips.sh — boot test of a locally loaded zenoh-pqc-fips runtime image.
#
#   sh ops/zenoh/pqc-image/smoke-fips.sh <runtime-image>
#
# Boots <runtime-image> with the full baked plugin set over a real TLS
# listener on the host network and fails unless:
#   - no plugin-ABI or boot failure is logged (F-122/F-136 class),
#   - the "goat FIPS: AWS-LC FIPS module active" boot marker is logged,
#   - the rest plugin answers on :8000 (zenohd and its plugins are live),
#   - fips-probe --connect, a FIPS client offering SecP256r1MLKEM768 first,
#     negotiates SecP256r1MLKEM768 (fips=true) with the running zenohd, and a
#     client offering X25519MLKEM768 first still negotiates X25519MLKEM768
#     (hop 4, program to router),
#   - the running zenohd's outbound TLS client, dialling fips-probe --serve
#     through its `connect` endpoint, offers SecP256r1MLKEM768 first: the
#     probe accepts every FIPS group and negotiates SecP256r1MLKEM768 with no
#     HelloRetryRequest (hop 5, router to router).
#
# The probe is the `probe` stage of Dockerfile.fips beside this script. Set
# PROBE_IMAGE to a loaded build of that stage to use it; otherwise the script
# builds it with `docker buildx build --target probe --load` in the current
# builder, which already holds the builder stage from the runtime build.
#
# Called by .github/workflows/zenoh-pqc-fips-image.yml before any push, and by
# any pipeline that builds this image from the same tree. Needs docker with
# buildx, openssl and curl; uses ports 7447, 7448 and 8000 on the host.
set -eu

IMAGE=${1:?usage: smoke-fips.sh <runtime-image>}
HERE=$(cd "$(dirname "$0")" && pwd)
WORK=$(mktemp -d)
NAME=zenoh-pqc-fips-smoke-$$

cleanup() {
  docker rm -f "$NAME" "$NAME-serve" >/dev/null 2>&1 || true
  rm -rf "$WORK"
}
trap cleanup EXIT

if [ -z "${PROBE_IMAGE:-}" ]; then
  PROBE_IMAGE=zenoh-pqc-fips-probe:smoke-$$
  docker buildx build --load --target probe \
    -f "$HERE/Dockerfile.fips" -t "$PROBE_IMAGE" "$HERE"
fi

# Throwaway P-256 server cert (same curve as the goat CA chain).
# basicConstraints CA:FALSE — `req -x509` defaults to CA:TRUE and webpki
# refuses a CA cert as end-entity (CaUsedAsEndEntity).
mkdir -p "$WORK/certs"
openssl ecparam -name prime256v1 -genkey -noout -out "$WORK/certs/key.pem"
openssl req -new -x509 -key "$WORK/certs/key.pem" -out "$WORK/certs/cert.pem" \
  -days 2 -subj "/CN=localhost" \
  -addext "subjectAltName=DNS:localhost,IP:127.0.0.1" \
  -addext "basicConstraints=critical,CA:FALSE" \
  -addext "keyUsage=digitalSignature" \
  -addext "extendedKeyUsage=serverAuth"
chmod 755 "$WORK" "$WORK/certs"
chmod 644 "$WORK"/certs/*

cat > "$WORK/smoke.json5" <<'EOF'
{
  mode: "router",
  listen: { endpoints: ["tls/0.0.0.0:7447"] },
  connect: { endpoints: ["tls/localhost:7448"] },
  transport: { link: { tls: {
    listen_certificate: "/certs/cert.pem",
    listen_private_key: "/certs/key.pem",
    root_ca_certificate: "/certs/cert.pem",
  } } },
  plugins_loading: { enabled: true, search_dirs: ["/"] },
  plugins: {
    rest: { http_port: 8000 },
    storage_manager: {
      backend_search_dirs: ["/opt/zenoh/plugins-baked"],
      volumes: { rocksdb: {} },
      storages: { smoke: { key_expr: "smoke/**", volume: { id: "rocksdb", dir: "smoke", create_db: true } } },
    },
  },
}
EOF
chmod 644 "$WORK/smoke.json5"

# Hop 5 listener: fips-probe --serve takes the one handshake zenohd's
# outbound client makes to its `connect` endpoint. Started first so the
# router's first dial reaches it.
docker run -d --name "$NAME-serve" --network host -v "$WORK/certs:/certs:ro" \
  "$PROBE_IMAGE" --serve 7448 /certs/cert.pem /certs/key.pem

docker run -d --name "$NAME" --network host \
  -v "$WORK/smoke.json5:/smoke.json5:ro" \
  -v "$WORK/certs:/certs:ro" \
  "$IMAGE" -c /smoke.json5
sleep 8
docker logs "$NAME" > "$WORK/smoke.log" 2>&1
cat "$WORK/smoke.log"

if grep -qi 'compatibility mismatch\|Cannot spawn\|panic' "$WORK/smoke.log"; then
  echo "::error::plugin ABI or boot failure"; exit 1
fi
grep -q 'goat FIPS: AWS-LC FIPS module active' "$WORK/smoke.log" \
  || { echo "::error::FIPS boot marker missing"; exit 1; }

# rest plugin answering == zenohd + plugins all live
curl -sSf -o "$WORK/router.json" http://127.0.0.1:8000/@/local/router
head -c 300 "$WORK/router.json"; echo

# Hop 4: a FIPS client offering SecP256r1MLKEM768 first negotiates it with
# the booted zenohd; an X25519MLKEM768-first client is still accepted.
docker run --rm --network host -v "$WORK/certs:/certs:ro" \
  "$PROBE_IMAGE" --connect 127.0.0.1:7447 localhost /certs/cert.pem

# Hop 5: the booted zenohd's outbound client offered SecP256r1MLKEM768 first.
SERVE_RC=$(docker wait "$NAME-serve")
docker logs "$NAME-serve" 2>&1
[ "$SERVE_RC" = 0 ] \
  || { echo "::error::zenohd outbound client did not offer SecP256r1MLKEM768 first"; exit 1; }

echo "smoke-fips: $IMAGE passed (FIPS marker, plugin ABI, rest, SecP256r1MLKEM768 in and out)"
