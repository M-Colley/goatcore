#!/usr/bin/env bash
# The nightly chaos run's fabric for trashgoat scenarios (ADR 1322 decision 3):
# a goat Zenoh router with a RocksDB storage for trashgoat/**, trashgoat, goat's
# own chaos publisher (goatstuff ops/goat-trashgoat), and goat's audit subscriber
# (goatstuff ops/zenoh-trial-peers/audit-subscriber) writing its records as
# NDJSON into FABRIC_AUDIT_DIR, all from their published images pinned by
# digest, on a Docker network of their own. The
# router's tcp listener is published on 127.0.0.1 for runner.py. CI only;
# never a standing goatnet.
#
# Usage: bash fabric.sh up | down | logs <dir>
#   FABRIC_PFX (default chaos-fabric) names the containers, the network and
#   the storage volume; FABRIC_PORT (default 27447) is the router's host port;
#   FABRIC_ROUTER_CONFIG (default fabric/router.json5) is the router's config,
#   which a planted defect replaces; FABRIC_AUDIT_DIR (required for up) is a
#   host directory the audit subscriber writes audit-<date>.ndjson into.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"

# Router: ops/pins/fleet-pins.yaml's zenoh-router fleet digest (zenohd 1.10.2,
# RocksDB backend baked in). trashgoat: goatstuff's image as published by
# goat-trashgoat-image.yml (built 2026-12-07).
ROUTER_IMAGE="ghcr.io/usareur-af/zenoh-pqc-fips@sha256:0f5265daf9cafa34e922b3df63026f24aa4f9f569b38e15e6fb5095e2a9588ef"
TRASHGOAT_IMAGE="ghcr.io/usareur-af/goat-trashgoat@sha256:945d8d6138487d01afc1e2c750eeaef72869c108ffeddcdddb09297c002c166a"
# goatstuff's audit-subscriber-image.yml (built 2026-12-10). Moved by hand:
# ops/pins/fleet-pins.yaml does not list this pin.
AUDIT_IMAGE="ghcr.io/usareur-af/goat-audit-subscriber@sha256:4cfd1d9c28fbda6dae7fc74b97d4b31c99dd96a56a72adbb0b1bc2b3e792a577"

PFX="${FABRIC_PFX:-chaos-fabric}"
PORT="${FABRIC_PORT:-27447}"
ROUTER_CONFIG="${FABRIC_ROUTER_CONFIG:-$HERE/fabric/router.json5}"
[[ -f "$ROUTER_CONFIG" ]] || { echo "fabric: no router config at $ROUTER_CONFIG" >&2; exit 2; }

down() {
  docker rm -f "$PFX-router" "$PFX-trashgoat" "$PFX-audit" >/dev/null 2>&1 || true
  docker volume rm "$PFX-data" >/dev/null 2>&1 || true
  docker network rm "$PFX" >/dev/null 2>&1 || true
}

up() {
  down
  docker network create "$PFX" >/dev/null
  docker volume create "$PFX-data" >/dev/null
  docker run -d --name "$PFX-router" --network "$PFX" -p "127.0.0.1:$PORT:7447" \
    -v "$ROUTER_CONFIG:/etc/zenoh/router.json5:ro" -v "$PFX-data:/var/zenoh" \
    -e ZENOH_BACKEND_ROCKSDB_ROOT=/var/zenoh "$ROUTER_IMAGE" -c /etc/zenoh/router.json5 >/dev/null
  for _ in $(seq 1 30); do
    docker logs "$PFX-router" 2>&1 | grep -q 'Successfully started plugin storage_manager' && break
    sleep 1
  done
  docker logs "$PFX-router" 2>&1 | grep -q 'Successfully started plugin storage_manager' \
    || { echo "::error::fabric: the router's storage manager did not start" >&2; docker logs "$PFX-router" 2>&1 | tail -20 >&2; return 1; }
  docker run -d --name "$PFX-trashgoat" --network "$PFX" \
    -e "TRASHGOAT_ENDPOINT=tcp/$PFX-router:7447" "$TRASHGOAT_IMAGE" >/dev/null
  for _ in $(seq 1 30); do
    docker logs "$PFX-trashgoat" 2>&1 | grep -q 'cold-start snapshot complete' && break
    sleep 1
  done
  docker logs "$PFX-trashgoat" 2>&1 | grep -q 'cold-start snapshot complete' \
    || { echo "::error::fabric: trashgoat did not open its session" >&2; docker logs "$PFX-trashgoat" 2>&1 | tail -20 >&2; return 1; }
  # The audit subscriber runs as a non-root user with no shell in its image:
  # its directory is a host directory it may write, its batch state is
  # initialized once for an empty stream, and its NDJSON lands beside it.
  local audit="${FABRIC_AUDIT_DIR:?set FABRIC_AUDIT_DIR to a host directory for the audit records}"
  mkdir -p "$audit" && chmod 0777 "$audit"
  local aenv=(-v "$audit:/var/lib/audit" -e "AUDIT_SUBSCRIBER_ENDPOINT=tcp/$PFX-router:7447"
    -e AUDIT_SUBSCRIBER_RECEIVING_SITE=chaos-ci -e AUDIT_SUBSCRIBER_ID=chaos-ci
    -e AUDIT_SUBSCRIBER_LOCAL_NDJSON_DIR=/var/lib/audit -e AUDIT_SUBSCRIBER_STATE_DIR=/var/lib/audit/state
    -e AUDIT_SUBSCRIBER_BATCH_INTERVAL_MS=1000)
  docker run --rm --network "$PFX" "${aenv[@]}" "$AUDIT_IMAGE" --initialize-state-after 0 >/dev/null 2>&1 \
    || { echo "::error::fabric: the audit subscriber's state did not initialize" >&2; return 1; }
  docker run -d --name "$PFX-audit" --network "$PFX" "${aenv[@]}" "$AUDIT_IMAGE" >/dev/null
  for _ in $(seq 1 30); do
    docker logs "$PFX-audit" 2>&1 | grep -q 'session open' && break
    sleep 1
  done
  docker logs "$PFX-audit" 2>&1 | grep -q 'session open' \
    || { echo "::error::fabric: the audit subscriber did not open its session" >&2; docker logs "$PFX-audit" 2>&1 | tail -20 >&2; return 1; }
  echo "fabric: router $PFX-router on 127.0.0.1:$PORT, trashgoat $PFX-trashgoat, audit $PFX-audit into $audit"
}

logs() { # logs <dir>: each container's log, for the artifact
  mkdir -p "$1"
  docker logs "$PFX-router" > "$1/router.log" 2>&1 || true
  docker logs "$PFX-trashgoat" > "$1/trashgoat.log" 2>&1 || true
  docker logs "$PFX-audit" > "$1/audit.log" 2>&1 || true
}

case "${1:-}" in
  up) up ;;
  down) down ;;
  logs) logs "${2:?logs <dir>}" ;;
  *) echo "usage: fabric.sh up | down | logs <dir>" >&2; exit 2 ;;
esac
