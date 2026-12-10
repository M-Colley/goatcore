#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# ops/quality/go/mutate.sh: mutation testing of Go packages with gremlins, judged against baseline.json.
#
#   mutate.sh --base REF               mutate only the lines changed since merge-base(REF, HEAD),
#                                      in every package with a changed non-test .go file
#   mutate.sh --scope NAME             one scope from scopes.tsv, every line
#   mutate.sh --scope all [--shard K/N]
#                                      every scope, or the K-th of N interleaved shards
#   --out DIR                          write one gremlins report per scope there (<scope>.json)
#   --write                            record the measured scores in baseline.json
#   --workers N                        mutants run at once (default 8)
#
# A package changed under --base that is no listed scope is reported under
# the name diff-<module>-<package> and has no score floor.
# Needs: go, gremlins (pinned in quality-go.yml), python3.
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../../.." && pwd)
base="" scope="" shard="" out="" write="" workers=8

while [ $# -gt 0 ]; do
  case "$1" in
    --base) base="$2"; shift 2 ;;
    --scope) scope="$2"; shift 2 ;;
    --shard) shard="$2"; shift 2 ;;
    --out) out="$2"; shift 2 ;;
    --write) write="--write"; shift ;;
    --workers) workers="$2"; shift 2 ;;
    -h|--help) sed -n '2,18p' "$0"; exit 0 ;;
    *) echo "mutate.sh: unknown argument $1" >&2; exit 2 ;;
  esac
done
if [ -z "$base" ] && [ -z "$scope" ]; then
  echo "mutate.sh: give --base REF or --scope NAME|all" >&2
  exit 2
fi

scopes() { grep -v '^#' "$here/scopes.tsv" | grep -v '^$'; }

all_modules() {
  git -C "$root" ls-files '*go.mod' | grep -v '/vendor/' | sed 's#/go.mod$##' | sort
}

owning_module() {
  best=""
  for m in $(all_modules); do
    case "$1" in "$m"/*) [ ${#m} -gt ${#best} ] && best="$m" ;; esac
  done
  printf '%s\n' "$best"
}

# plan: lines of "scope<TAB>module<TAB>package"
plan=""
if [ -n "$scope" ]; then
  if [ "$scope" = all ]; then
    plan=$(scopes)
    if [ -n "$shard" ]; then
      k=${shard%/*} n=${shard#*/}
      plan=$(printf '%s\n' "$plan" | awk -v k="$k" -v n="$n" -F'\t' '(NR - 1) % n == k - 1')
    fi
  else
    plan=$(scopes | awk -F'\t' -v s="$scope" '$1 == s')
    [ -n "$plan" ] || { echo "mutate.sh: no scope $scope in scopes.tsv" >&2; exit 2; }
  fi
else
  files=$(git -C "$root" diff --name-only --diff-filter=d "$base...HEAD" -- '*.go' | grep -v '_test\.go$' || true)
  for f in $files; do
    m=$(owning_module "$f")
    [ -n "$m" ] || continue
    pkg="./$(dirname "${f#"$m"/}")"
    [ "$pkg" = "./." ] && pkg="."
    name=$(scopes | awk -F'\t' -v m="$m" -v p="$pkg" '$2 == m && $3 == p {print $1}')
    [ -n "$name" ] || name="diff-$(printf '%s' "$m" | tr '/' '_')-$(printf '%s' "$pkg" | tr -d '.' | tr '/' '_' | sed 's/^_//')"
    plan="$plan$name	$m	$pkg
"
  done
  plan=$(printf '%s' "$plan" | sort -u)
fi
if [ -z "$plan" ]; then
  echo "mutate.sh: nothing to mutate"
  exit 0
fi

[ -n "$out" ] || out=$(mktemp -d)
mkdir -p "$out"
failed=""
while IFS="$(printf '\t')" read -r name m pkg; do
  echo "mutate.sh: $name ($m $pkg)"
  # gremlins' five default mutators plus the two that flip a decision outright:
  # && <-> || and break <-> continue
  set -- unleash --workers "$workers" --invert-logical --invert-loopctrl --output "$out/$name.json"
  [ -n "$base" ] && set -- "$@" --diff "$base"
  start=$(date +%s)
  if ! (cd "$root/$m" && gremlins "$@" "$pkg" > "$out/$name.log" 2>&1); then
    echo "mutate.sh: gremlins failed on $name (log: $out/$name.log)"
    tail -20 "$out/$name.log"
    rm -f "$out/$name.json"
    failed="$failed $name"
    continue
  fi
  echo "mutate.sh: $name took $(( $(date +%s) - start ))s"
done <<PLAN
$plan
PLAN
set -- --results "$out"
[ -n "$write" ] && set -- "$@" --write
rc=0
python3 "$here/quality.py" score "$@" || rc=$?
if [ -n "$failed" ]; then
  echo "mutate.sh: gremlins did not finish on:$failed"
  rc=1
fi
exit "$rc"
