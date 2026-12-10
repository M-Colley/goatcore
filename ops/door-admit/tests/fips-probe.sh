#!/usr/bin/env bash
# fips-probe.sh: prove a door-admit image runs on the Go Cryptographic Module and
# that its mutual-TLS listener negotiates only what it must.
#
#   fips-probe.sh <image>
#
# The probe every encrypted hop carries (docs/design/validated-encryption-every-hop.md
# §2 and the door-admit row; ADR 1302 decision 10, ADR 1305 decision 7):
#   1. The module: the image carries GODEBUG=fips140=only, the binary carries the
#      build setting GOFIPS140=v1.0.0-c2097c7c, and the running door-admit logs
#      "goat FIPS" with fips140_enabled and fips140_enforced true; `door-admit health`
#      answers "ok" on the loopback health listener.
#   2. The listener, from a client in FIPS mode (tests/probeclient, built with
#      GOFIPS140 and run under fips140=only): TLS 1.3 with a SPIFFE client
#      certificate, the group negotiated (SecP256r1MLKEM768 when offered first and
#      for Go's default list after a retry, P-256 alone, P-384 alone), and the
#      refusals (X25519MLKEM768 alone, X25519 alone, TLS 1.2, no client certificate,
#      a SPIFFE ID not allowed).
#
# Needs: docker. Runs on bash 3.2. Exit 0 when every check passes.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
MODDIR="$(cd "$HERE/.." && pwd)"
IMAGE="${1:?usage: fips-probe.sh <image>}"
MODULE="v1.0.0-c2097c7c"
GO_IMAGE="${GO_IMAGE:-$(sed -n 's/^FROM \(golang:[^ ]*\) AS build$/\1/p' "$MODDIR/Dockerfile")}"
[ -n "$GO_IMAGE" ] || { echo "FATAL no build image in $MODDIR/Dockerfile"; exit 1; }

WORK="$(mktemp -d)"
NAME="door-admit-probe-$$"
cleanup() { docker rm -f "$NAME" >/dev/null 2>&1 || true; rm -rf "$WORK"; }
trap cleanup EXIT

fails=0
check() { # name, then a command that succeeds when the check passes
  local name="$1"; shift
  if "$@"; then echo "PASS $name"; else echo "FAIL $name"; fails=$((fails + 1)); fi
}

# The FIPS client, in the Go image the door-admit build uses.
gorun() {
  docker run --rm --network host -v "$MODDIR:/src:ro" -v "$WORK:/work" -w /src \
    -e GOFIPS140="$MODULE" -e GODEBUG=fips140=only -e GOFLAGS=-buildvcs=false -e GOCACHE=/tmp/gocache -e GOPATH=/tmp/gopath \
    -u "$(id -u):$(id -g)" "$GO_IMAGE" go run ./tests/probeclient "$@"
}

# 1. The module.
env_has_only() { docker image inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$IMAGE" | grep -qx 'GODEBUG=fips140=only'; }
check "the image sets GODEBUG=fips140=only" env_has_only

docker create --name "$NAME-bin" "$IMAGE" >/dev/null
docker cp "$NAME-bin:/usr/local/bin/door-admit" "$WORK/door-admit" >/dev/null
docker rm "$NAME-bin" >/dev/null
binary_has_module() {
  docker run --rm -v "$WORK:/work:ro" "$GO_IMAGE" go version -m /work/door-admit | grep -qx "	build	GOFIPS140=$MODULE"
}
check "the binary is built with GOFIPS140=$MODULE" binary_has_module

gorun certs /work
printf '{"service":"probe","rule_text":"probe rule","admit":{"aff_ids":[],"groups":[],"emails":[]}}\n' > "$WORK/rules.json"
chmod 0644 "$WORK"/*.pem "$WORK/rules.json"
chmod 0755 "$WORK"

docker run -d --name "$NAME" -p 127.0.0.1::8443 -v "$WORK:/svid:ro" "$IMAGE" \
  --listen 0.0.0.0:8443 --upstream http://192.0.2.1:80 --rules /svid/rules.json \
  --tls-cert /svid/door-admit.pem --tls-key /svid/door-admit-key.pem --tls-bundle /svid/bundle.pem \
  --allow-client-id spiffe://zagros.example/oauth2-proxy-ext-probe >/dev/null
PORT="$(docker port "$NAME" 8443/tcp | head -1 | sed 's/.*://')"

started=""
for _ in $(seq 1 50); do
  if docker logs "$NAME" 2>&1 | grep -q '"event":"start"'; then started=yes; break; fi
  sleep 0.2
done
if [ -z "$started" ]; then docker logs "$NAME" 2>&1 | tail -20; echo "FATAL door-admit did not start"; exit 1; fi

fips_line() { docker logs "$NAME" 2>&1 | grep '"msg":"goat FIPS"'; }
module_on() {
  fips_line | grep -q '"fips140_enabled":true' && fips_line | grep -q '"fips140_enforced":true' &&
    fips_line | grep -q "\"gofips140\":\"$MODULE\""
}
check "the running process reports the module enabled and enforced" module_on

health_ok() { [ "$(docker exec "$NAME" /usr/local/bin/door-admit health)" = "ok" ]; }
check "door-admit health answers ok on the loopback health listener" health_ok

# 2. The listener.
set +e
gorun dial "127.0.0.1:$PORT" /work
dial_fails=$?
set -e
fails=$((fails + dial_fails))

if [ "$fails" -ne 0 ]; then
  docker logs "$NAME" 2>&1 | tail -20
  echo "fips-probe: $fails check(s) failed"
  exit 1
fi
echo "fips-probe: every check passed"
