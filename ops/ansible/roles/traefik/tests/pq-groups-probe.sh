#!/usr/bin/env bash
# ADR 1305 key-exchange probe for Traefik's TLS server side (hops 1 and 2 of
# docs/design/validated-encryption-every-hop.md section 7.2).
#
# Starts the pinned Traefik image with two TLS option sets that mirror the
# ones goatcore renders, and handshakes with a Go 1.26 client built with the
# Go Cryptographic Module v1.0.0 (GOFIPS140=v1.0.0-c2097c7c):
#
#   front  `default` option set, as in traefik-acme/mgmt-dynamic.yml.j2: serves
#          browsers and goat clients alike (ADR 1305 decision 3: unchanged)
#   mtls   RequireAndVerifyClientCert, TLS 1.3, as in crutch-mtls
#          (roles/goat-public-mtls-crutch) and zenoh-door-mtls
#          (traefik-acme/mgmt-dynamic.yml.j2): serves goat components only
#
# Neither option set names a group (no curvePreferences), which is how both
# templates ship. Checks:
#   1. front, client in FIPS mode offering SecP256r1MLKEM768 first -> SecP256r1MLKEM768
#   2. front, browser-like offer (Go default, X25519MLKEM768 first) -> X25519MLKEM768
#   3. mtls,  client in FIPS mode with a client certificate offering
#             SecP256r1MLKEM768 first -> SecP256r1MLKEM768
#   4. mtls,  same client without a certificate -> refused
#   5. mtls,  client in FIPS mode offering only P-256 -> CurveP256 (the
#             groups clients use today stay accepted: ADR 1305 decision 5 step 1)
#
# Usage: ops/ansible/roles/traefik/tests/pq-groups-probe.sh [traefik-image]
#   The image defaults to traefik_image in ../defaults/main.yml.
# Needs: docker. Runs on bash 3.2.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
TRAEFIK_IMAGE="${1:-}"
if [ -z "$TRAEFIK_IMAGE" ]; then
  TRAEFIK_IMAGE="$(sed -n 's/^traefik_image: *"\(.*\)"$/\1/p' "$HERE/../defaults/main.yml")"
fi
[ -n "$TRAEFIK_IMAGE" ] || { echo "pq-groups-probe: no Traefik image (traefik_image not found in defaults)" >&2; exit 2; }
GO_IMAGE="${GO_IMAGE:-golang:1.26.11-bookworm@sha256:dc40a13b61304647ed7e5d581d246b86413dfc29d63c6d018310feb93cd98fc0}"
GOFIPS140_SNAPSHOT="v1.0.0-c2097c7c"

ID="pqgroups-$$"
NET="$ID-net"
TRAEFIK="$ID-traefik"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/pq-groups-probe.XXXXXX")"
ME="$(id -u):$(id -g)"

cleanup() {
  docker rm -f "$TRAEFIK" >/dev/null 2>&1 || true
  docker network rm "$NET" >/dev/null 2>&1 || true
  chmod -R u+w "$WORK" 2>/dev/null || true
  rm -rf "$WORK"
}
trap cleanup EXIT

go_run() {
  docker run --rm --user "$ME" --network "$NET" \
    -e HOME=/w -e GOCACHE=/w/.gocache -e GOPATH=/w/.gopath -e GOFLAGS=-modcacherw -e GOTOOLCHAIN=local \
    -v "$WORK:/w" -v "$HERE/pq-groups-probe:/src:ro" -w /w "$@"
}

docker network create "$NET" >/dev/null

echo "[pq-groups-probe] building the client with GOFIPS140=$GOFIPS140_SNAPSHOT in $GO_IMAGE"
go_run -e CGO_ENABLED=0 -e GOFIPS140="$GOFIPS140_SNAPSHOT" "$GO_IMAGE" \
  go build -o /w/probe /src/main.go
go_run "$GO_IMAGE" go version -m /w/probe | grep -q "GOFIPS140=$GOFIPS140_SNAPSHOT" \
  || { echo "pq-groups-probe: client not built with GOFIPS140=$GOFIPS140_SNAPSHOT" >&2; exit 1; }
go_run "$GO_IMAGE" /w/probe gen /w

cat > "$WORK/dynamic.yml" <<'EOF'
tls:
  options:
    default:
      minVersion: VersionTLS12
      cipherSuites:
        - TLS_AES_256_GCM_SHA384
        - TLS_CHACHA20_POLY1305_SHA256
    goat-mtls:
      minVersion: VersionTLS13
      clientAuth:
        clientAuthType: RequireAndVerifyClientCert
        caFiles:
          - /certs/ca.pem
  certificates:
    - certFile: /certs/server.pem
      keyFile: /certs/server.key
http:
  routers:
    front:
      rule: "Host(`front.example.org`)"
      entryPoints: [websecure]
      service: noop@internal
      tls: {}
    mtls:
      rule: "Host(`mtls.example.org`)"
      entryPoints: [websecure]
      service: noop@internal
      tls:
        options: goat-mtls
EOF

echo "[pq-groups-probe] starting $TRAEFIK_IMAGE"
docker run -d --name "$TRAEFIK" --network "$NET" -v "$WORK:/certs:ro" "$TRAEFIK_IMAGE" \
  --entrypoints.websecure.address=:8443 \
  --providers.file.filename=/certs/dynamic.yml \
  --log.level=ERROR >/dev/null

dial() {
  # dial <fips:yes|no> <sni> <groups> [client-cert]
  local godebug="fips140=off"
  [ "$1" = yes ] && godebug="fips140=only"
  local extra=""
  [ "${4:-}" = cert ] && extra="-cert /w/client.pem -key /w/client.key"
  # shellcheck disable=SC2086
  go_run -e GODEBUG="$godebug" "$GO_IMAGE" /w/probe dial \
    -addr "$TRAEFIK:8443" -sni "$2" -ca /w/ca.pem -groups "$3" $extra
}

ready=no
i=0
while [ $i -lt 30 ]; do
  if dial no front.example.org CurveP256 >/dev/null 2>&1; then ready=yes; break; fi
  i=$((i + 1))
  sleep 1
done
if [ "$ready" != yes ]; then
  echo "pq-groups-probe: Traefik did not complete a handshake within 30 s" >&2
  docker logs "$TRAEFIK" 2>&1 | tail -n 20 >&2
  exit 1
fi

checks=0
failed=0
expect() {
  # expect <name> <expected-prefix> <dial args...>
  local name="$1" want="$2"
  shift 2
  local got
  got="$(dial "$@" 2>&1 || true)"
  checks=$((checks + 1))
  case "$got" in
    "$want"*) echo "PASS $name: $got" ;;
    *) echo "FAIL $name: want '$want...', got: $got"; failed=$((failed + 1)) ;;
  esac
}

expect "front, FIPS client, SecP256r1MLKEM768 first" "group=SecP256r1MLKEM768 version=TLS 1.3 fips140=true" \
  yes front.example.org SecP256r1MLKEM768,CurveP256
expect "front, browser-like offer" "group=X25519MLKEM768 version=TLS 1.3 fips140=false" \
  no front.example.org default
expect "mtls, FIPS client with certificate, SecP256r1MLKEM768 first" "group=SecP256r1MLKEM768 version=TLS 1.3 fips140=true" \
  yes mtls.example.org SecP256r1MLKEM768,CurveP256 cert
expect "mtls, FIPS client without certificate" "refused:" \
  yes mtls.example.org SecP256r1MLKEM768,CurveP256
expect "mtls, FIPS client with certificate, P-256 only" "group=CurveP256 version=TLS 1.3 fips140=true" \
  yes mtls.example.org CurveP256 cert

echo "pq-groups-probe: $TRAEFIK_IMAGE: $checks checks, $failed failed"
[ "$failed" -eq 0 ]
