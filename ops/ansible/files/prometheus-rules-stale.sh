#!/usr/bin/env bash
# prometheus-rules-stale.sh <container> <path>...
#
# Prometheus reads its configuration and rule files when it starts. The deploys
# restart it from a handler when a staged file changes, and a run interrupted
# between the copy and the handler leaves the new files on disk with the old set
# loaded; the next run sees identical files and notifies nothing. This compares
# the running state instead: it prints one STALE line when <container> started
# before the newest of the given files was written. A directory stands for the
# *.yml files directly in it.
#
# Prints nothing when the container does not exist: `docker compose up` creates
# it from the files on disk. Always exits 0 when it could decide; the caller
# notifies its restart handler on STALE.
set -euo pipefail

[ "$#" -ge 2 ] || { echo "usage: $0 <container> <path>..." >&2; exit 2; }
container=$1
shift

started=$(docker inspect -f '{{.State.StartedAt}}' "$container" 2>/dev/null) || exit 0
started_s=$(date -d "$started" +%s)

newest=$(find "$@" -maxdepth 1 -type f -name '*.yml' -printf '%T@ %p\n' 2>/dev/null | sort -n | tail -n 1)
[ -n "$newest" ] || exit 0
written_s=${newest%%.*}
path=${newest#* }

if [ "$written_s" -ge "$started_s" ]; then
  echo "STALE $container started $started, before $path was written ($(date -u -d "@$written_s" +%Y-%m-%dT%H:%M:%SZ))"
fi
