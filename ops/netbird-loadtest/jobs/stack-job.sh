#!/usr/bin/env bash
# Relay job template: the stack side of one or more NetBird load-test runs,
# one after another. Submit it together with jobs/peers-job.sh, both filled by
# submit.sh with the same commit and run list. The submitter fills STACK_ADDR
# and PEERS_ADDR (the two hosts' private addresses) at submit time; they are
# never committed.
set -euo pipefail
GOATCORE_REF=__GOATCORE_REF__
STACK_ADDR=__STACK_ADDR__
PEERS_ADDR=__PEERS_ADDR__
MAX_S=__MAX_S__
RUNS="__RUNS__"
src="$RUN_SCRATCH/goatcore"
git init -q "$src" && git -C "$src" remote add origin https://github.com/USAREUR-AF/goatcore.git
git -C "$src" sparse-checkout set ops/netbird-loadtest ops/pins ops/upstream/deps
git -C "$src" fetch -q --depth 1 --filter=blob:none origin "$GOATCORE_REF" && git -C "$src" checkout -q FETCH_HEAD
echo "goatcore $(git -C "$src" rev-parse HEAD)"
rc=0
IFS=';' read -r -a runs <<< "$RUNS"
for r in "${runs[@]}"; do
  label="${r%%:*}"
  bash "$src/ops/netbird-loadtest/stack/run.sh" --run-id "$label" --stack-addr "$STACK_ADDR" --peers-addr "$PEERS_ADDR" \
    --out "$RUN_DIR/$label/stack" --max-s "$MAX_S" || rc=1
done
exit "$rc"
