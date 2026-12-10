#!/bin/sh
# smoke-fips.sh — boot test of a locally loaded zenoh-pqc-fips runtime image.
#
#   sh ops/zenoh/pqc-image/smoke-fips.sh <runtime-image>
#
# Boots <runtime-image> with the full baked plugin set over a real mutual-TLS
# listener on the host network, in the shape the goat-zenoh and
# goat-zenoh-edge roles render (a listener that requires a client
# certificate, an outbound `connect` that presents its own, one trust root,
# close_link_on_expiration), and fails unless:
#   - no plugin-ABI or boot failure is logged (F-122/F-136 class),
#   - the "goat FIPS: AWS-LC FIPS module active" boot marker is logged,
#   - the rest plugin answers on :8000 (zenohd and its plugins are live),
#   - fips-probe --connect, against the listener (hop 4, program to router;
#     hop 6, partner to edge router): an approved mutual handshake (TLS 1.3,
#     TLS_AES_256_GCM_SHA384, P-256, client certificate) is accepted; a
#     ChaCha20-only offer (TLS 1.3 and TLS 1.2), an X25519-only offer and a
#     handshake with no client certificate are refused with an alert; a FIPS
#     client offering SecP256r1MLKEM768 first ends on it, and one offering
#     X25519MLKEM768 first still ends on X25519MLKEM768,
#   - fips-probe --serve, dialled by the running zenohd's outbound client
#     through its `connect` endpoint (hop 5, router to router): zenohd
#     presents its connect_certificate, verified against the trust root, and
#     offers SecP256r1MLKEM768 first, with no HelloRetryRequest,
#   - fips-probe --serve-after-classical, the router's next two dials: the
#     first answered by a server that accepts P-256 alone (the handshake ends
#     on P-256), the second's ClientHello must lead with the same
#     SecP256r1MLKEM768 key share again. zenohd builds a new rustls
#     ClientConfig per dial, so nothing from dial 1 carries into dial 2; this
#     holds a later zenohd to that.
# It then boots the image a second time with GOAT_ZENOH_KX_PQ_ONLY=true
# (ADR 1305 decision 5 step 3) and fails unless the boot marker names
# "SecP256r1MLKEM768 only", the listener makes the approved handshake on
# SecP256r1MLKEM768 and refuses a P-256-only and an X25519MLKEM768-first
# FIPS client besides the refusals above (fips-probe --connect --pq-only),
# and the outbound client offers SecP256r1MLKEM768 and no other group
# (fips-probe --serve --pq-only). A third start with
# GOAT_ZENOH_KX_PQ_ONLY=yes must exit without serving.
#
# Output follows the shared probe format of the encryption-on-every-hop
# probes: one PASS or FAIL line per check, then a last line.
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
  docker rm -f "$NAME" "$NAME-serve" "$NAME-hint" "$NAME-bad" >/dev/null 2>&1 || true
  rm -rf "$WORK"
}
trap cleanup EXIT

if [ -z "${PROBE_IMAGE:-}" ]; then
  PROBE_IMAGE=zenoh-pqc-fips-probe:smoke-$$
  docker buildx build --load --target probe \
    --build-context vendor="$HERE/../../../vendor" \
    -f "$HERE/Dockerfile.fips" -t "$PROBE_IMAGE" "$HERE"
fi

# Throwaway P-256 chain (the curve of the goat CA chain): a root, the
# router's listener leaf, its outbound (connect) leaf, a program's client
# leaf, and the leaf fips-probe --serve answers with. Leaves carry
# basicConstraints CA:FALSE: webpki refuses a CA certificate as an end
# entity (CaUsedAsEndEntity).
mkdir -p "$WORK/certs"
C="$WORK/certs"
openssl ecparam -name prime256v1 -genkey -noout -out "$C/ca.key"
openssl req -new -x509 -key "$C/ca.key" -out "$C/ca.pem" -days 2 \
  -subj "/CN=smoke-fips root" \
  -addext "basicConstraints=critical,CA:TRUE" \
  -addext "keyUsage=critical,keyCertSign,cRLSign"
leaf() { # name extendedKeyUsage
  openssl ecparam -name prime256v1 -genkey -noout -out "$C/$1.key"
  openssl req -new -key "$C/$1.key" -out "$C/$1.csr" -subj "/CN=$1"
  printf '%s\n' "subjectAltName=DNS:localhost,IP:127.0.0.1" \
    "basicConstraints=critical,CA:FALSE" "keyUsage=digitalSignature" \
    "extendedKeyUsage=$2" > "$C/$1.ext"
  openssl x509 -req -in "$C/$1.csr" -CA "$C/ca.pem" -CAkey "$C/ca.key" \
    -CAcreateserial -days 2 -extfile "$C/$1.ext" -out "$C/$1.pem"
}
leaf router serverAuth
leaf inward clientAuth
leaf client clientAuth
leaf peer serverAuth
chmod 755 "$WORK" "$C"
chmod 644 "$C"/*

cat > "$WORK/smoke.json5" <<'EOF'
{
  mode: "router",
  listen: { endpoints: ["tls/0.0.0.0:7447"] },
  connect: { endpoints: ["tls/localhost:7448"] },
  transport: { link: { tls: {
    root_ca_certificate: "/certs/ca.pem",
    listen_certificate: "/certs/router.pem",
    listen_private_key: "/certs/router.key",
    connect_certificate: "/certs/inward.pem",
    connect_private_key: "/certs/inward.key",
    enable_mtls: true,
    close_link_on_expiration: true,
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

FAILED=0

# One boot of the router with each live probe. $1: "" for steps 1 and 2, or
# --pq-only for GOAT_ZENOH_KX_PQ_ONLY=true (step 3).
boot() {
  PQ=$1
  if [ -n "$PQ" ]; then KX=true; MARK="SecP256r1MLKEM768 only"; else KX=false; MARK="SecP256r1MLKEM768 preferred"; fi
  echo "--- boot: GOAT_ZENOH_KX_PQ_ONLY=$KX"
  docker rm -f "$NAME" "$NAME-serve" >/dev/null 2>&1 || true

  # Hop 5 listener: fips-probe --serve takes the one handshake zenohd's
  # outbound client makes to its `connect` endpoint, and requires the client
  # certificate zenohd is configured to present. Started first so the
  # router's first dial reaches it.
  docker run -d --name "$NAME-serve" --network host -v "$WORK/certs:/certs:ro" \
    "$PROBE_IMAGE" --serve 7448 /certs/peer.pem /certs/peer.key /certs/ca.pem /certs/inward.pem ${PQ:+"$PQ"}

  docker run -d --name "$NAME" --network host \
    -e GOAT_ZENOH_KX_PQ_ONLY=$KX \
    -v "$WORK/smoke.json5:/smoke.json5:ro" \
    -v "$WORK/certs:/certs:ro" \
    "$IMAGE" -c /smoke.json5
  sleep 8
  docker logs "$NAME" > "$WORK/smoke.log" 2>&1
  cat "$WORK/smoke.log"

  if grep -qi 'compatibility mismatch\|Cannot spawn\|panic' "$WORK/smoke.log"; then
    echo "::error::plugin ABI or boot failure"; exit 1
  fi
  if grep -q "goat FIPS: AWS-LC FIPS module active; $MARK key exchange" "$WORK/smoke.log"; then
    echo "PASS  module: AWS-LC FIPS module active in zenohd, $MARK ($(grep -m1 'goat FIPS:' "$WORK/smoke.log"))"
  else
    echo "FAIL  module: FIPS boot marker naming \"$MARK\" missing"; FAILED=$((FAILED + 1))
  fi

  # rest plugin answering == zenohd + plugins all live
  curl -sSf -o "$WORK/router.json" http://127.0.0.1:8000/@/local/router
  head -c 300 "$WORK/router.json"; echo

  # Hops 4 and 6: the listener, with each client of the probe.
  docker run --rm --network host -v "$WORK/certs:/certs:ro" \
    "$PROBE_IMAGE" --connect 127.0.0.1:7447 localhost /certs/ca.pem /certs/client.pem /certs/client.key ${PQ:+"$PQ"} \
    || FAILED=$((FAILED + 1))

  # Hop 5: the booted zenohd's outbound client, mutual, SecP256r1MLKEM768
  # first (and alone, with --pq-only).
  SERVE_RC=$(docker wait "$NAME-serve")
  docker logs "$NAME-serve" 2>&1
  [ "$SERVE_RC" = 0 ] || FAILED=$((FAILED + 1))

  # Hop 5 after a classical answer, steps 1 and 2 only (the step 3 router
  # offers no P-256): the router keeps redialling its connect endpoint, and
  # the next two dials meet a P-256-only server, then a ClientHello reader.
  if [ -z "$PQ" ]; then
    docker rm -f "$NAME-hint" >/dev/null 2>&1 || true
    docker run -d --name "$NAME-hint" --network host -v "$WORK/certs:/certs:ro" \
      "$PROBE_IMAGE" --serve-after-classical 7448 /certs/peer.pem /certs/peer.key /certs/ca.pem /certs/inward.pem
    HINT_RC=$(docker wait "$NAME-hint")
    docker logs "$NAME-hint" 2>&1
    [ "$HINT_RC" = 0 ] || FAILED=$((FAILED + 1))
  fi
}

boot ""
boot --pq-only
docker rm -f "$NAME" >/dev/null 2>&1 || true

# A value other than "true" or "false" stops zenohd before it serves.
docker run --name "$NAME-bad" --network host -e GOAT_ZENOH_KX_PQ_ONLY=yes \
  -v "$WORK/smoke.json5:/smoke.json5:ro" -v "$WORK/certs:/certs:ro" \
  "$IMAGE" -c /smoke.json5 > "$WORK/bad.log" 2>&1 &
BAD_PID=$!
sleep 8
if kill -0 "$BAD_PID" 2>/dev/null; then
  echo "FAIL  switch: zenohd with GOAT_ZENOH_KX_PQ_ONLY=yes is still running"; FAILED=$((FAILED + 1))
elif grep -q 'GOAT_ZENOH_KX_PQ_ONLY must be "true" or "false"' "$WORK/bad.log"; then
  echo "PASS  switch: GOAT_ZENOH_KX_PQ_ONLY=yes stops zenohd before it serves ($(grep -m1 'GOAT_ZENOH_KX_PQ_ONLY' "$WORK/bad.log"))"
else
  echo "FAIL  switch: zenohd with GOAT_ZENOH_KX_PQ_ONLY=yes exited without the refusal line"; cat "$WORK/bad.log"
  FAILED=$((FAILED + 1))
fi

if [ "$FAILED" -ne 0 ]; then
  echo "::error::smoke-fips: $IMAGE: $FAILED probe step(s) failed"
  echo "smoke-fips: $FAILED part(s) failed"
  exit 1
fi
echo "smoke-fips: every part passed ($IMAGE: FIPS marker, plugin ABI, rest, mutual TLS in and out, SecP256r1MLKEM768 in and out, SecP256r1MLKEM768 again after a P-256 answer, step 3 switch)"
