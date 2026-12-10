#!/usr/bin/env bash
# controller-builds.sh — every binary a stand-up or a join would otherwise
# compile on the operator's machine in the middle of a phase, built here.
#
# Some artifacts a deploy copies to a host are Go programs built from this
# tree on the machine that runs the deploy (gitignored build output), and
# some tools the deploy runs locally are built the first time they are used.
# Left to the plays, that compile happens inside a phase: minutes, on a cold
# build cache, that read as a slow deploy. This builds each of them, says how
# long each took, and leaves the plays' own "build if absent" tasks with
# nothing to do.
#
#   ops/scripts/controller-builds.sh           build what is missing or stale
#   ops/scripts/controller-builds.sh --check   build nothing; exit 1 naming what a phase would compile
#   ops/scripts/controller-builds.sh --list    the artifacts, one per line
#
# An artifact is stale when it is missing or older than any Go source it is
# built from. Standup phase 1 and join-node phase 1 run this (GB-393 when a
# build fails). Needs go and make on the operator's machine.
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
MODE=build
case "${1:-}" in
  --check) MODE=check ;;
  --list) MODE=list ;;
  '') ;;
  *) echo "usage: controller-builds.sh [--check | --list]" >&2; exit 2 ;;
esac

# name | source directory | artifact (relative to the repository) | build command, run in the source directory
# time-hygiene: the Makefile cross-compiles every command for both host
# architectures; the ntp-health-agent role copies bin/linux-<arch>/ntp-health-agent.
# enrollment: the tools the certificate mint and the name snapshot run locally, built
# with the Go Cryptographic Module (GOFIPS140; docs/design/validated-encryption-every-hop.md row 8).
SPEC="time-hygiene|ops/time-hygiene|ops/time-hygiene/bin/linux-amd64/ntp-health-agent|make build
time-hygiene-arm64|ops/time-hygiene|ops/time-hygiene/bin/linux-arm64/ntp-health-agent|make build
cert-sign|ops/enrollment|ops/enrollment/bin/cert-sign|env GOFIPS140=v1.0.0-c2097c7c go build -o bin/cert-sign ./cmd/cert-sign
ca-init|ops/enrollment|ops/enrollment/bin/ca-init|env GOFIPS140=v1.0.0-c2097c7c go build -o bin/ca-init ./cmd/ca-init
name-snapshot-sign|ops/enrollment|ops/enrollment/bin/name-snapshot-sign|env GOFIPS140=v1.0.0-c2097c7c go build -o bin/name-snapshot-sign ./cmd/name-snapshot-sign"

stale() {  # stale <source dir> <artifact>: 0 when the artifact is missing or older than a Go source
  [ -f "$REPO/$2" ] || return 0
  [ -n "$(find "$REPO/$1" -name '*.go' -newer "$REPO/$2" -print 2>/dev/null | head -1)" ]
}

if [ "$MODE" = list ]; then
  printf '%s\n' "$SPEC" | while IFS='|' read -r name src art cmd; do echo "$art"; done
  exit 0
fi

rc=0; total=0
while IFS='|' read -r name src art cmd; do
  [ -d "$REPO/$src" ] || { echo "controller build: $name: $src is not in this tree; skipped"; continue; }
  if ! stale "$src" "$art"; then
    echo "controller build: $name current (0 s)"
    continue
  fi
  if [ "$MODE" = check ]; then
    echo "controller build: $name is missing or older than its source; a phase would compile it: run ops/scripts/controller-builds.sh" >&2
    rc=1
    continue
  fi
  t0=$(date +%s)
  if ( cd "$REPO/$src" && $cmd ) >/dev/null 2>"$REPO/$src/.controller-build.err"; then
    dt=$(( $(date +%s) - t0 )); total=$(( total + dt ))
    rm -f "$REPO/$src/.controller-build.err"
    echo "controller build: $name built in $dt s"
  else
    echo "GB-393: controller build of $name failed ($cmd, in $src):" >&2
    tail -n 20 "$REPO/$src/.controller-build.err" >&2 || true
    rm -f "$REPO/$src/.controller-build.err"
    rc=1
  fi
done <<SPEC_END
$SPEC
SPEC_END
[ "$MODE" = build ] && echo "controller builds: $total s compiling"
exit $rc
