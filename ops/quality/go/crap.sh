#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# ops/quality/go/crap.sh: per-function CRAP for Go modules, judged against baseline.json.
#
# For each module it runs `go test -coverprofile` (statement coverage per
# function from `go tool cover -func`) and gocyclo (cyclomatic complexity per
# function), then quality.py joins them on file and start line and computes
# CRAP = comp^2 * (1 - cov)^3 + comp.
#
#   crap.sh --base REF            modules with a .go file changed since merge-base(REF, HEAD);
#                                 fails on a new or changed function over the threshold
#   crap.sh MODULE...             the named modules (repo-relative, e.g. ops/snitch)
#   crap.sh all                   every Go module except those in crap-skip.txt
#   --write                       record the measured over-threshold functions in baseline.json
#   --out DIR                     keep the coverage and complexity files there
#
# Store tests in goat-id-console and goat-zenoh-portal need TEST_PG_DSN (see
# their internal/pgtest) on a server with track_commit_timestamp = on;
# without it they skip and coverage reads lower. ops/enrollment and
# ops/wg-cp0-mesh-reach build against libpcsclite (pkg-config, libpcsclite-dev).
# Needs: go, gocyclo (pinned in quality-go.yml), python3.
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../../.." && pwd)
base="" write="" out="" modules=""

all_modules() {
  git -C "$root" ls-files '*go.mod' | grep -v '/vendor/' | sed 's#/go.mod$##' | sort
}

# drop the modules crap-skip.txt names
measurable() {
  grep -vxF -f <(sed 's/[[:space:]]*#.*//' "$here/crap-skip.txt" | grep -v '^$') || true
}

while [ $# -gt 0 ]; do
  case "$1" in
    --base) base="$2"; shift 2 ;;
    --write) write="--write"; shift ;;
    --out) out="$2"; shift 2 ;;
    all) modules="$modules $(all_modules | measurable | tr '\n' ' ')"; shift ;;
    -h|--help) sed -n '2,20p' "$0"; exit 0 ;;
    *) modules="$modules $1"; shift ;;
  esac
done

# the module that owns a file: the longest module directory that prefixes it
owning_module() {
  best=""
  for m in $(all_modules); do
    case "$1" in "$m"/*) [ ${#m} -gt ${#best} ] && best="$m" ;; esac
  done
  printf '%s\n' "$best"
}

if [ -n "$base" ] && [ -z "$modules" ]; then
  modules=$(git -C "$root" diff --name-only --diff-filter=d "$base...HEAD" -- '*.go' \
    | while read -r f; do owning_module "$f"; done | { grep -v '^$' || true; } | measurable | sort -u | tr '\n' ' ')
fi
if [ -z "$modules" ]; then
  echo "crap.sh: no Go module to measure"
  exit 0
fi

[ -n "$out" ] || out=$(mktemp -d)
mkdir -p "$out"
rc=0
for m in $modules; do
  slug=$(printf '%s' "$m" | tr '/' '_')
  echo "crap.sh: measuring $m"
  if ! (cd "$root/$m" && go test -count=1 -coverprofile="$out/$slug.cov" ./... > "$out/$slug.test.log" 2>&1); then
    echo "crap.sh: go test failed in $m; coverage is not trustworthy (log: $out/$slug.test.log)"
    tail -20 "$out/$slug.test.log"
    rc=1
    continue
  fi
  (cd "$root/$m" && go tool cover -func="$out/$slug.cov") > "$out/$slug.cover"
  # gocyclo exits 1 whenever it lists a function, which -over 0 always does
  (cd "$root/$m" && gocyclo -over 0 -ignore '_test\.go$|\.pb\.go$|(^|/)testdata/|(^|/)vendor/' .) > "$out/$slug.cyclo" || true
  [ -s "$out/$slug.cyclo" ] || { echo "crap.sh: gocyclo listed no function in $m"; exit 1; }
  printf '%s\n' "$m" > "$out/$slug.module"
done
[ "$rc" = 0 ] || exit "$rc"
set -- --data "$out"
[ -n "$base" ] && set -- "$@" --base "$base"
[ -n "$write" ] && set -- "$@" --write
python3 "$here/quality.py" crap "$@"
