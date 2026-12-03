#!/usr/bin/env bash
# The shards of run.sh (HARNESS_SHARD=i/n) take every scenario exactly once
# between them, for the shard count CI uses and for others. No containers.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
fails=0
ok() { echo "  ok    $*"; }
bad() { echo "  FAIL  $*"; fails=$((fails + 1)); }
all="$(cd "$HERE" && printf '%s\n' scenarios/*.sh | sort)"
total="$(printf '%s\n' "$all" | wc -l | tr -d ' ')"
if [[ "$(HARNESS_LIST=1 "$HERE/run.sh" | sort)" == "$all" ]]; then ok "no shard: all $total scenarios"; else bad "no shard does not list every scenario"; fi
for n in 1 2 3 4 7; do
  got="$(for ((i = 0; i < n; i++)); do HARNESS_SHARD="$i/$n" HARNESS_LIST=1 "$HERE/run.sh"; done | sort)"
  if [[ "$got" == "$all" ]]; then ok "$n shard(s): each of $total scenarios exactly once"; else bad "$n shard(s): the union is not every scenario exactly once"; fi
done
if [[ "$(HARNESS_LIST=1 "$HERE/run.sh" netbird-c1-setup-key-both-sides)" == "scenarios/netbird-c1-setup-key-both-sides.sh" ]]; then ok "a named scenario is the selection"; else bad "a named scenario is not the selection"; fi
for wrong in 3/3 x/2 1 2/0 -1/2; do
  if HARNESS_SHARD="$wrong" HARNESS_LIST=1 "$HERE/run.sh" >/dev/null 2>&1; then bad "HARNESS_SHARD=$wrong accepted"; else ok "HARNESS_SHARD=$wrong refused"; fi
done
if (( fails > 0 )); then echo "FAIL: $fails check(s)"; exit 1; fi
echo "== all checks passed"
