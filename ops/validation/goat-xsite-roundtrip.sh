#!/usr/bin/env bash
# goat-xsite-roundtrip.sh — prove that a sample put through one site's router
# reaches a subscriber on another site's router, in both directions, with the
# goat CLI only.
#
#   goat-xsite-roundtrip.sh <context-a> <context-b>
#
# Each context is an operator context of one site (CN operator-trial-peer,
# installed by `ops/scripts/create-founder-identity.sh <site> --operator` as
# <site>-operator). Two routers of one goatnet carry each other's samples only
# under ops/** and attest/schema/** (ADR 1020; rule router-peer-w-federated in
# roles/goat-zenoh), and the operator is the designed writer of ops/**. So the
# sample is a put on ops/xsite/<publishing context>, and the subscriber listens
# on ops/xsite/** through the other context. A site's own `goat hello` stays a
# same-site check (row goat-hello-roundtrip): hello/** never crosses.
#
# Prints `xsite: PASS …` when both directions arrived, `xsite: FAIL …` naming
# the direction that did not; exit 0 only on PASS, exit 3 when a context is not
# installed on this machine. Nothing is stored.
# Used by the acceptance assay's tutorial-2 row (ops/validation/acceptance-tests.yaml).
set -euo pipefail

[ $# -eq 2 ] || { echo "usage: goat-xsite-roundtrip.sh <context-a> <context-b>" >&2; exit 2; }
export NO_COLOR=1 GOAT_NO_FUN=1 RUST_LOG=error
wait_for="${GOAT_XSITE_WAIT:-40s}"
settle="${GOAT_XSITE_SETTLE:-4}"

# goat runs its in-process sandbox for a context with no profile: the put would
# reach nothing and read as a broken link between the sites. A missing context
# is exit 3 (the row reads it UNKNOWN), naming the command that installs it.
ctx_root="${GOAT_PROFILE_DIR:-$HOME/.goat}/contexts"
for ctx in "$1" "$2"; do
  if [ ! -f "$ctx_root/$ctx/profile.toml" ]; then
    how="the operator context of that site (tutorial 02, checkpoint 2)"
    case "$ctx" in
      *-operator) how="ops/scripts/create-founder-identity.sh ${ctx%-operator} --operator (tutorial 02, checkpoint 2)" ;;
    esac
    echo "xsite: no goat context $ctx at $ctx_root/$ctx; install it with $how"
    exit 3
  fi
done

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

# one_way <publisher> <subscriber>: the subscriber must be declared before the
# one-shot put, or it misses it.
one_way() {
  local pub_ctx="$1" sub_ctx="$2" key="ops/xsite/$1" sub_pid
  goat --context "$sub_ctx" sub 'ops/xsite/**' --keys-only --take 1 --for "$wait_for" \
    >"$work/sub.out" 2>"$work/sub.err" &
  sub_pid=$!
  sleep "$settle"
  if ! goat --context "$pub_ctx" pub "$key" --payload "xsite $(date -u +%s)" >"$work/pub.out" 2>"$work/pub.err"; then
    kill "$sub_pid" 2>/dev/null || true
    echo "xsite: FAIL $pub_ctx could not put $key: $(tail -n 1 "$work/pub.err")"
    return 1
  fi
  wait "$sub_pid" || true
  if grep -qxF "$key" "$work/sub.out" || grep -qF "$key " "$work/sub.out"; then
    echo "$key put via $pub_ctx, received via $sub_ctx"
    return 0
  fi
  echo "xsite: FAIL $sub_ctx did not receive $key within $wait_for ($(tail -n 1 "$work/sub.err" 2>/dev/null))"
  return 1
}

there="$(one_way "$1" "$2")" || { echo "$there"; exit 1; }
back="$(one_way "$2" "$1")" || { echo "$back"; exit 1; }
echo "xsite: PASS $there; $back"
