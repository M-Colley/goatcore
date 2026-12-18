#!/usr/bin/env bash
# door-proxy.sh — the ssh ProxyCommand for a host reached through an env door.
#
#   ProxyCommand=../scripts/door-proxy.sh <env> <door-port> <door-user> %h %p
#
# (the path is relative to ops/ansible, where every run that reads the door
# inventories starts). It stands in for the plain
# `ssh -W %h:%p -p <door-port> <door-user>@127.0.0.1` the door inventories
# carried, and adds one thing: before connecting it checks that the door's local
# port-forward is alive (an SSH identification line comes back through it) and
# lands on the door's target (the host's own name, read once for each listener),
# and when it does not, it reopens the door with door-open.sh, whose reuse-or-replace
# logic decides how. A forward that dies mid-run then costs the next connection
# a reopen, and the ssh retries in ansible.cfg cover the gap, instead of the
# whole run failing with "Connection to UNKNOWN port 65535 timed out".
#
# stdout is the ssh channel: everything this script says goes to stderr, and
# door-open.sh's own output goes to its log in ${TMPDIR}/goat-doors.
#
# Concurrent connections (ansible forks) share one reopen: the first takes a
# lock, the rest wait for it and then use the door it opened. The reopen runs
# detached, so it finishes even when the ssh that started it gives up first.
set -uo pipefail

ENV="${1:-}"; PORT="${2:-}"; USER_="${3:-}"; HOST="${4:-}"; HPORT="${5:-}"
[ -n "$ENV" ] && [ -n "$PORT" ] && [ -n "$USER_" ] && [ -n "$HOST" ] && [ -n "$HPORT" ] || {
  echo "usage: $0 <env> <door-port> <door-user> <host> <port>" >&2; exit 2; }

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RUN_DIR="${TMPDIR:-/tmp}/goat-doors"
mkdir -p "$RUN_DIR"
LOCK="${RUN_DIR}/${ENV}.reopen.lock"
LOG="${RUN_DIR}/${ENV}.reopen.log"
CONFIRMED_FILE="${RUN_DIR}/${ENV}.confirmed"
REOPEN_WAIT=120

# The host behind the port is the door's target. door-open.sh records the listener
# it confirmed and the target it confirmed it for. Another listener, or another target
# in the registry since, is asked for its name once, then recorded.
door_is_target() {
  local pid target name
  pid="$(lsof -nP -t -iTCP:"$PORT" -sTCP:LISTEN 2>/dev/null | head -1)"
  target="$("$HERE/env-door.sh" "$ENV" --print 2>/dev/null | sed -n 's/^# door: [^ ]* -> \([^ ]*\) .*/\1/p' | head -1)"
  [ -n "$target" ] || return 1
  [ -n "$pid" ] && [ "$pid $target" = "$(cat "$CONFIRMED_FILE" 2>/dev/null)" ] && return 0
  name="$(ssh -p "$PORT" -o BatchMode=yes -o ConnectTimeout=5 -o StrictHostKeyChecking=no \
    -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR "${USER_}@127.0.0.1" 'head -n 1 /etc/hostname' </dev/null 2>/dev/null)"
  [ "$name" = "$target" ] || return 1
  [ -z "$pid" ] || echo "$pid $target" >"$CONFIRMED_FILE"
}

# Alive = an SSH identification line comes back through the forward within 5 s.
# A listening port alone is not enough: a forward whose far end is gone keeps
# its local listener and passes nothing.
door_alive() {
  local line=""
  { exec 9<>"/dev/tcp/127.0.0.1/${PORT}"; } 2>/dev/null || return 1
  IFS= read -r -t 5 line <&9
  exec 9<&- 9>&-
  case "$line" in SSH-*) door_is_target; return ;; esac
  return 1
}

lock_holder_alive() {
  local pid
  pid=$(cat "$LOCK/pid" 2>/dev/null) || return 1
  [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null
}

reopen() {
  local waited=0
  until mkdir "$LOCK" 2>/dev/null; do
    # Another connection holds the lock and is reopening this door: wait for
    # it. A lock whose holder is gone is taken over.
    if [ "$waited" -ge 2 ] && ! lock_holder_alive; then rm -rf "$LOCK"; continue; fi
    [ "$waited" -ge "$REOPEN_WAIT" ] && return 1
    sleep 1; waited=$((waited + 1))
  done
  echo $$ >"$LOCK/pid"
  echo "door-proxy: door ${ENV} (127.0.0.1:${PORT}) is not answering as its target; reopening it with door-open.sh unless it does on a second look (log: ${LOG})" >&2
  # Detached, in its own process group and off this ssh's pipes, so the reopen
  # completes even when the ssh that started it times out and stops this script.
  # The second look (the holder before this one may have reopened the door
  # already) runs in the worker too: a door that accepts and sends nothing costs
  # this script one 5 s read before the worker starts, which ssh's ConnectTimeout
  # of 10 s (ansible.cfg) leaves time for, not two.
  set -m
  ( door_alive || "$HERE/door-open.sh" "$ENV"; rm -rf "$LOCK" ) </dev/null >>"$LOG" 2>&1 &
  echo $! >"$LOCK/pid"
  set +m
  while [ -d "$LOCK" ] && [ "$waited" -lt "$REOPEN_WAIT" ]; do sleep 1; waited=$((waited + 1)); done
  door_alive
}

door_alive || reopen || {
  echo "door-proxy: door ${ENV} did not reopen within ${REOPEN_WAIT}s; see ${RUN_DIR}/${ENV}.reopen.log" >&2
  exit 255
}

# A door that stops passing data without closing is noticed here: four unanswered
# keepalives, 15 s apart, end this hop, and ssh's retry starts a new one.
exec ssh -o BatchMode=yes -o ConnectTimeout=10 \
  -o ServerAliveInterval=15 -o ServerAliveCountMax=4 \
  -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR \
  -W "${HOST}:${HPORT}" -p "$PORT" "${USER_}@127.0.0.1"
