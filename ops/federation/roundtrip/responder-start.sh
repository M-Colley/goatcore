#!/usr/bin/env bash
# responder-start.sh: start responder.py on the receiving core, once per partner.
#
#   { cat responder-start.sh responder.py; } | BASE=<our REST> bash -s -- <their wire prefix> <one of our release sets>
#   e.g.                                       BASE=http://127.0.0.1:8000 bash -s -- from/zagros release/all
#
# Phase 14 (ops/federation/standup/acceptance.sh) streams this script followed by
# responder.py to our core over the same ssh it streams fedcheck.sh over; nothing is
# copied to the host. bash reads a script from a pipe a line at a time, so the last
# line below runs with responder.py still unread on stdin, and reads it from there.
#
# The responder runs detached and outlives this run: the partner's round trip needs it
# whenever their phase 14 runs. Its process name is
#   goat-fed-responder.py:<their wire prefix>:<sha256 of responder.py, 12 hex>
# so a second start for the same partner keeps the running one, and a changed
# responder.py replaces it. Its output is discarded: it writes only failed
# acknowledgements, and an unattended process keeps no growing log.
#
# Prints one line: `responder: running ...`, `responder: started ...`, or
# `responder: not started: <why>` (exit 1). Exit 2 on wrong arguments.
set -u

responder_start() {
  local wire="${1:-}" set="${2:-}" src sha name pids p kept=""
  case "$wire" in from/?*) ;; *) echo "responder: not started: '$wire' is not a wire prefix (from/<them>)"; return 2 ;; esac
  case "$set" in release/?*) ;; *) echo "responder: not started: '$set' is not a release set (release/<set>)"; return 2 ;; esac
  src=$(cat)
  case "$src" in *"fedcheck-ack"*) ;; *) echo "responder: not started: responder.py did not follow on stdin"; return 1 ;; esac
  command -v python3 >/dev/null 2>&1 || { echo "responder: not started: no python3 on this host"; return 1; }
  sha=$(printf '%s' "$src" | { sha256sum 2>/dev/null || shasum -a 256; } | cut -c1-12)
  name="goat-fed-responder.py:$wire:"
  pids=$(pgrep -f "^$name" 2>/dev/null || true)
  for p in $pids; do
    if pgrep -f "^$name$sha " 2>/dev/null | grep -qx "$p"; then
      kept="$p"
    else
      kill "$p" 2>/dev/null || true
    fi
  done
  if [ -n "$kept" ]; then
    echo "responder: running for $wire (pid $kept, responder.py $sha)"
    return 0
  fi
  local detach=nohup
  command -v setsid >/dev/null 2>&1 && detach=setsid
  # shellcheck disable=SC2016 # expanded by the inner bash, from its arguments
  BASE="${BASE:-http://127.0.0.1:8000}" $detach bash -c 'exec -a "$0" python3 -c "$1" "$2" "$3"' \
    "$name$sha" "$src" "$wire" "$set" </dev/null >/dev/null 2>&1 &
  local pid=$!
  sleep 1
  if kill -0 "$pid" 2>/dev/null; then
    echo "responder: started for $wire, acknowledging under $set/fedcheck-ack (pid $pid, responder.py $sha)"
    return 0
  fi
  echo "responder: not started: it exited at once (python3 -c responder.py $wire $set)"
  return 1
}

responder_start "$@"
