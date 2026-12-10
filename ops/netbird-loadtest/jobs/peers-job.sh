#!/usr/bin/env bash
# Relay job template: the peer side of one or more NetBird load-test runs (see
# jobs/stack-job.sh). RUNS is "<label>:<peers/run.sh options>;..." e.g.
# "baseline:--peers 50 --rosenpass off;rosenpass:--peers 50 --rosenpass on".
set -euo pipefail
GOATCORE_REF=__GOATCORE_REF__
STACK_ADDR=__STACK_ADDR__
PEERS_ADDR=__PEERS_ADDR__
RUNS="__RUNS__"
src="$RUN_SCRATCH/goatcore"
git init -q "$src" && git -C "$src" remote add origin https://github.com/USAREUR-AF/goatcore.git
git -C "$src" sparse-checkout set ops/netbird-loadtest ops/pins ops/upstream/deps
git -C "$src" fetch -q --depth 1 --filter=blob:none origin "$GOATCORE_REF" && git -C "$src" checkout -q FETCH_HEAD
echo "goatcore $(git -C "$src" rev-parse HEAD)"
rc=0
IFS=';' read -r -a runs <<< "$RUNS"
for r in "${runs[@]}"; do
  label="${r%%:*}" args="${r#*:}"
  # shellcheck disable=SC2086
  bash "$src/ops/netbird-loadtest/peers/run.sh" --run-id "$label" --stack-addr "$STACK_ADDR" --peers-addr "$PEERS_ADDR" \
    --out "$RUN_DIR/$label/peers" $args || rc=1
done
exit "$rc"
