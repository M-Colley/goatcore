#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
#
# Runs Vector, and stops it when the SVID files its spiffe-helper writes change,
# so that the container's restart policy starts it again with them (ADR 1331).
#
# Vector reads a TLS certificate, key and CA file once, when it builds the
# component that names them, and keeps the bytes. A SIGHUP reload rebuilds only
# the components whose configuration text changed, and the `vector` source and
# sink watch no files, so neither a reload nor --watch-config picks up a rotated
# SVID. A SPIRE SVID lives an hour and the helper rewrites it at half its life:
# without a restart, the receiver's certificate and the sender's expire and
# every new connection between them is refused. Vector stops gracefully on
# SIGTERM, and its disk buffers and source checkpoints survive the restart.
#
# A sink still retrying with the old certificate, against a peer that has
# already restarted with the new bundle, can never drain; Vector would wait its
# default 60 s graceful shutdown limit for it. The limit here is 10 s, the time
# `docker stop` gives a container before it kills it anyway. Events not yet
# delivered stay in the sinks' disk buffers.
#
# The entrypoint of both Vector containers: vector-svid-restart.sh <vector args>.
#   SVID_DIR           the helper's output directory (default /svid)
#   SVID_POLL_SECONDS  how often the files are compared (default 15)
#   VECTOR_GRACEFUL_SHUTDOWN_LIMIT_SECS  Vector's own; 10 unless set
set -u
dir="${SVID_DIR:-/svid}"
poll="${SVID_POLL_SECONDS:-15}"
export VECTOR_GRACEFUL_SHUTDOWN_LIMIT_SECS="${VECTOR_GRACEFUL_SHUTDOWN_LIMIT_SECS:-10}"

svid_sum() {
  cat "$dir"/* 2>/dev/null | cksum
}

before="$(svid_sum)"
vector "$@" &
pid=$!
trap 'kill -TERM "$pid" 2>/dev/null' TERM INT

while kill -0 "$pid" 2>/dev/null; do
  sleep "$poll" &
  wait $! 2>/dev/null
  if [ "$(svid_sum)" != "$before" ] && kill -0 "$pid" 2>/dev/null; then
    echo "vector-svid-restart: the SVID in $dir changed; stopping Vector so it restarts with it" >&2
    kill -TERM "$pid"
    wait "$pid"
    exit 0
  fi
done
wait "$pid"
