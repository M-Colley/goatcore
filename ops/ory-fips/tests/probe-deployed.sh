#!/usr/bin/env bash
# Probe for the Ory images as a goatnet runs them (row 1 of
# docs/design/validated-encryption-every-hop.md, probe spec in its section 2).
# probe.sh proves the images on a stack it starts itself; this script proves
# the Kratos and Hydra containers that the ory role's compose project
# (ops/compose/mgmt-host/docker-compose.ory.yml) is running on this host.
#
# Usage: ops/ory-fips/tests/probe-deployed.sh [--module-only] <kratos-image> <hydra-image>
#
#   <kratos-image>, <hydra-image>  the FIPS images the goatnet is pinned to,
#                                  by digest (goat-ory-kratos-fips@sha256:...,
#                                  goat-ory-hydra-fips@sha256:...).
#
# Run it on the mgmt host, as a user that can run docker. It proves:
#   1. The running containers are the pinned FIPS images: each container's
#      image is the image the pin names.
#   2. The module. Each container's binary was built with
#      GOFIPS140=v1.0.0-c2097c7c (the snapshot CMVP certificate 5247 covers),
#      and its serving process, PID 1, runs with GODEBUG=fips140=only
#      (Kratos) or fips140=on (Hydra), read from the process's own
#      environment, so nothing in the compose file or its .env overrides the
#      image's setting.
#   3. Each serving process answers its readiness check in that mode, so
#      migrations and serving run with the module in approved mode.
#   4. The TLS hops and sign-in, on these same images: probe.sh runs against
#      the running containers' image IDs on this host (TLS on all four ports,
#      ChaCha20-Poly1305 and X25519-only refused, the key-exchange group, and
#      a Kratos login through a Hydra authorization-code flow). The goatnet's
#      own Kratos and Hydra ports serve plain HTTP behind the front door;
#      TLS on that hop is row 7. --module-only skips this part.
#
# Containers are found by their compose service label; KRATOS_CONTAINER and
# HYDRA_CONTAINER name them instead.
#
# Needs: docker; for part 4, what probe.sh needs. Runs on bash 3.2.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
MODULE="v1.0.0-c2097c7c"

MODULE_ONLY=0
if [ "${1:-}" = "--module-only" ]; then MODULE_ONLY=1; shift; fi
KRATOS_IMAGE="${1:?usage: probe-deployed.sh [--module-only] <kratos-image> <hydra-image>}"
HYDRA_IMAGE="${2:?usage: probe-deployed.sh [--module-only] <kratos-image> <hydra-image>}"

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
FAILS=0

pass() { printf 'PASS  %s\n' "$*"; }
fail() { printf 'FAIL  %s\n' "$*"; FAILS=$((FAILS + 1)); }
die() { printf 'FATAL %s\n' "$*" >&2; exit 1; }

container_of() { # <service>; the one running container of that compose service
    svc="$1"
    ids="$(docker ps -q --filter "label=com.docker.compose.service=$svc" --filter status=running)"
    n="$(printf '%s' "$ids" | grep -c . || true)"
    [ "$n" -eq 1 ] || die "expected one running '$svc' container, found $n (set $(printf %s "$svc" | tr '[:lower:]' '[:upper:]')_CONTAINER)"
    printf '%s\n' "$ids"
}

KC="${KRATOS_CONTAINER:-$(container_of kratos)}"
HC="${HYDRA_CONTAINER:-$(container_of hydra)}"

for c in kratos hydra; do
    case "$c" in
        kratos) ctr="$KC"; pin="$KRATOS_IMAGE"; mode=only; ready="http://127.0.0.1:4434/admin/health/ready" ;;
        hydra) ctr="$HC"; pin="$HYDRA_IMAGE"; mode=on; ready="http://127.0.0.1:4445/health/ready" ;;
    esac
    name="$(docker inspect --format '{{.Name}}' "$ctr" | sed 's#^/##')"

    # --- 1. the pinned image ------------------------------------------------
    running_id="$(docker inspect --format '{{.Image}}' "$ctr")"
    pin_id="$(docker image inspect --format '{{.Id}}' "$pin" 2>/dev/null || true)"
    if [ -z "$pin_id" ]; then
        fail "$c: the pinned image $pin is not on this host"
    elif [ "$running_id" = "$pin_id" ]; then
        pass "$c: container $name runs the pinned image $pin"
    else
        fail "$c: container $name runs $(docker inspect --format '{{.Config.Image}}' "$ctr") ($running_id), not the pin $pin ($pin_id)"
    fi

    # --- 2. the module ------------------------------------------------------
    bin="$WORK/$c.bin"
    if docker cp -q "$ctr:/usr/bin/$c" "$bin" 2>/dev/null \
        && grep -a -q -F "$(printf '\tGOFIPS140=%s' "$MODULE")" "$bin"; then
        pass "$c: the running binary was built with GOFIPS140=$MODULE"
    else
        fail "$c: the running binary does not carry GOFIPS140=$MODULE"
    fi
    rm -f "$bin"
    if docker exec "$ctr" cat /proc/1/environ 2>/dev/null | tr '\0' '\n' | grep -qx "GODEBUG=fips140=$mode"; then
        pass "$c: the serving process runs with GODEBUG=fips140=$mode"
    else
        fail "$c: the serving process does not run with GODEBUG=fips140=$mode"
    fi

    # --- 3. serving in that mode --------------------------------------------
    if docker exec "$ctr" wget -q -O /dev/null "$ready" 2>/dev/null; then
        pass "$c: the serving process answers its readiness check"
    else
        fail "$c: the serving process does not answer $ready"
    fi
done

# --- 4. the TLS hops and sign-in on the same images ------------------------
if [ "$MODULE_ONLY" -eq 0 ]; then
    echo "--- probe.sh on the running images"
    if "$HERE/probe.sh" "$(docker inspect --format '{{.Image}}' "$KC")" \
        "$(docker inspect --format '{{.Image}}' "$HC")"; then
        pass "probe.sh passes on the running images"
    else
        fail "probe.sh fails on the running images"
    fi
fi

if [ "$FAILS" -ne 0 ]; then
    echo "ory-fips deployed probe: $FAILS check(s) failed"
    exit 1
fi
echo "ory-fips deployed probe: every check passed"
