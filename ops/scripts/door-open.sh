#!/usr/bin/env bash
# door-open.sh — open an env door and prove it landed, in one command.
#
# ops/scripts/env-door.sh runs the SSM port-forward in the FOREGROUND, so using
# it means backgrounding it by hand, guessing how long to wait, and finding out
# it never came up when an ansible run reports `unreachable=1` against a host
# that is perfectly healthy. This wrapper does the waiting and the proving.
#
# Door facts (port, user, target host) are NOT restated here — they are read
# back out of env-door.sh, which is the one place they are decided (ADR 1117,
# docs/design/env-doors.md).
#
# usage:
#   ops/scripts/door-open.sh <env>           # open (or reuse) the door, verify, print usage
#   ops/scripts/door-open.sh <env> --status  # report only; never opens anything
#   ops/scripts/door-open.sh <env> --close   # close a door this script opened
#
# A door is OPEN only when an SSH identification line (SSH-2.0-...) comes back
# through it within 15 s (DOOR_BANNER_TIMEOUT): a listening port is not enough. When
# a fresh door gives no banner, this script closes that session and opens one
# more, once; a second silent door is refused with GB-006.
#
# It also counts as open only when the host behind it is the door's target: its
# /etc/hostname, read through the door, names it. On another name, a door this
# script started is replaced; a listener it did not start is left alone, and the
# open is refused naming the host that answered.
#
# envs: whatever env-door.sh accepts .
set -uo pipefail

ENV="${1:-}"
MODE="${2:---open}"
[ -n "$ENV" ] || { echo "usage: $0 <env> [--status|--close]" >&2; exit 1; }

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_DOOR="${REPO_ROOT}/scripts/env-door.sh"
# The AWS profile the printed deploy line runs under: GOAT_AWS_PROFILE, else
# the checkout's deploy.aws_profile, else `default`, the order env-door.sh reads.
AWS_PROFILE_NAME="${GOAT_AWS_PROFILE:-$("${REPO_ROOT}/scripts/project-setting.sh" deploy aws_profile 2>/dev/null)}"
AWS_PROFILE_NAME="${AWS_PROFILE_NAME:-default}"
RUN_DIR="${TMPDIR:-/tmp}/goat-doors"
mkdir -p "$RUN_DIR"

# Inside an aws-vault subshell (a run under ops/scripts/with-aws, whose ssh
# connections reopen a dead door through door-proxy.sh) env-door.sh's with-aws
# uses the credentials already in the environment instead of nesting aws-vault.

# Read the door's facts from the script that owns them. --print also runs
# env-door.sh's own assert that the two door inventories agree with it, so a
# drifted door fails here rather than connecting somewhere unintended.
FACTS=$("$ENV_DOOR" "$ENV" --print 2>&1) || { echo "$FACTS" >&2; exit 1; }
PORT=$(echo "$FACTS" | sed -n 's/.*local port \([0-9]*\).*/\1/p' | head -1)
TARGET=$(echo "$FACTS" | sed -n 's/^# door: [^ ]* -> \([^ ]*\) .*/\1/p' | head -1)
USER_=$(echo "$FACTS" | sed -n "s/^#   ssh -p ${PORT} \([^@]*\)@127.0.0.1.*/\1/p" | head -1)
[ -n "$PORT" ] && [ -n "$TARGET" ] && [ -n "$USER_" ] || {
  echo "door-open: could not read port/target/user out of env-door.sh --print." >&2
  echo "           That script's output shape changed; fix the parse here." >&2
  exit 1
}
PIDFILE="${RUN_DIR}/${ENV}.pid"
LOGFILE="${RUN_DIR}/${ENV}.log"
# The listener this script confirmed, "<listener pid> <target>": door-proxy.sh
# reads it so a live, confirmed door costs no further read.
CONFIRMED_FILE="${RUN_DIR}/${ENV}.confirmed"

port_open() { nc -z 127.0.0.1 "$PORT" >/dev/null 2>&1; }

# The door can hold its local port while nothing answers behind it: the TCP
# connect succeeds (the listener is local) and then no byte arrives. An SSH
# server speaks first, so the first line through the door is its
# identification string. Read it with a bound; a silent door fails here in
# BANNER_TIMEOUT seconds instead of hanging an ssh or ansible run.
BANNER_TIMEOUT="${DOOR_BANNER_TIMEOUT:-15}"
BANNER=""
banner_ok() {
  local line=""
  BANNER=""
  { exec 9<>"/dev/tcp/127.0.0.1/${PORT}"; } 2>/dev/null || return 1
  IFS= read -r -t "$BANNER_TIMEOUT" line <&9
  exec 9<&- 9>&-
  line="${line%$'\r'}"
  case "$line" in
    SSH-*) BANNER="$line"; return 0 ;;
  esac
  return 1
}

# The door is env-door.sh, which execs with-aws, aws ssm start-session and
# session-manager-plugin under it; the plugin holds the port. Killing only the
# pid this script recorded leaves the plugin listening, so the door stays open.
# The door is started as its own process group (set -m below) and stopped as
# one. A door opened before that is found by the port: a session-manager-plugin
# listening on it is stopped too.
close_door() {
  local pid left p
  pid=$(cat "$PIDFILE" 2>/dev/null)
  rm -f "$PIDFILE" "$CONFIRMED_FILE"
  if [ -n "$pid" ]; then
    kill -TERM -- "-$pid" 2>/dev/null || kill -TERM "$pid" 2>/dev/null
  fi
  for _ in 1 2 3 4 5 6 7 8 9 10; do port_open || return 0; sleep 1; done
  [ -n "$pid" ] && kill -KILL -- "-$pid" 2>/dev/null
  left=$(lsof -nP -t -iTCP:"$PORT" -sTCP:LISTEN 2>/dev/null)
  for p in $left; do
    case "$(ps -o comm= -p "$p" 2>/dev/null)" in
      *session-manager*) kill -TERM "$p" 2>/dev/null ;;  # comm is cut to 15 characters on Linux
    esac
  done
  for _ in 1 2 3 4 5; do port_open || return 0; sleep 1; done
  echo "door ${ENV}: port ${PORT} still listening after close (pids: ${left:-unknown}); not a door this script can stop." >&2
  return 1
}

# An open local port only proves something is listening. SSM keeps the local
# listener up while the far end is gone, and an SSM session idle-times out at
# ~20 min, so "port open" and "door usable" are different facts. Only an ssh
# that reaches the host settles it.
# landed is the name the host that answered gives itself; on_target says whether it
# is the door's target.
listener() { lsof -nP -t -iTCP:"$PORT" -sTCP:LISTEN 2>/dev/null | head -1; }
landed=""; asked_of=""
ssh_lands() {
  asked_of="$(listener)"
  landed="$(ssh -p "$PORT" -o BatchMode=yes -o ConnectTimeout=10 \
      -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR \
      "${USER_}@127.0.0.1" 'head -n 1 /etc/hostname' </dev/null 2>/dev/null)"
}
on_target() { [ "$landed" = "$TARGET" ]; }
# Recorded only when the listener is still the one that was asked for the name.
confirm_door() {
  local pid
  pid="$(listener)"
  if [ -n "$pid" ] && [ "$pid" = "$asked_of" ]; then echo "$pid $TARGET" >"$CONFIRMED_FILE"; else rm -f "$CONFIRMED_FILE"; fi
}
# The listener belongs to the door this script started: it is in that door's process
# group, which outlives the door's first process. With no listener pid to read, the
# door's first process must still run.
ours() {
  local pid left
  pid="$(cat "$PIDFILE" 2>/dev/null)"
  [ -n "$pid" ] || return 1
  left="$(listener)"
  if [ -z "$left" ]; then kill -0 "$pid" 2>/dev/null; return; fi
  [ "$(ps -o pgid= -p "$left" 2>/dev/null | tr -d ' ')" = "$pid" ]
}
# close_own — stop the door this script started. A listener another session started,
# which can have taken the port meanwhile, is left alone.
close_own() {
  local pid
  if ours; then close_door; return; fi
  pid="$(cat "$PIDFILE" 2>/dev/null)"
  rm -f "$PIDFILE" "$CONFIRMED_FILE"
  [ -z "$pid" ] || kill -TERM -- "-$pid" 2>/dev/null
  port_open || return 0
  echo "door-open: port ${PORT} is held by a session this script did not open; it is left alone. Close that session, then open door ${ENV} again." >&2
  return 1
}

case "$MODE" in
  --status)
    if port_open && ! banner_ok; then echo "door ${ENV}: port ${PORT} listening but no SSH banner within ${BANNER_TIMEOUT}s — stale session, re-open with: $0 ${ENV}"; exit 1
    elif port_open && ssh_lands && ! on_target; then echo "door ${ENV}: port ${PORT} lands on ${landed:-a host that gives no name}, not on ${TARGET}"; exit 1
    elif port_open && on_target; then echo "door ${ENV}: OPEN and landing on ${TARGET} (127.0.0.1:${PORT}; ${BANNER})"; exit 0
    elif port_open; then echo "door ${ENV}: port ${PORT} listening but ssh does not land — stale session, re-open"; exit 1
    else echo "door ${ENV}: closed"; exit 1; fi
    ;;
  --close)
    if [ -f "$PIDFILE" ]; then
      pid=$(cat "$PIDFILE")
      close_door || exit 1
      echo "door ${ENV}: closed (pid ${pid}, port ${PORT} free)"
    else
      echo "door ${ENV}: no pidfile here; if a door is open it was started elsewhere." >&2
      exit 1
    fi
    exit 0
    ;;
esac

open_door() {
  echo "door ${ENV}: opening via env-door.sh (log: ${LOGFILE})"
  # Job control on: the background door gets its own process group (its pid),
  # which close_door stops as a whole.
  set -m
  nohup "$ENV_DOOR" "$ENV" >"$LOGFILE" 2>&1 &
  echo $! >"$PIDFILE"
  set +m

  for _ in $(seq 1 30); do port_open && break; sleep 1; done
  if ! port_open; then
    echo "door ${ENV}: port ${PORT} never came up after 30s. Last output:" >&2
    tail -5 "$LOGFILE" >&2
    exit 1
  fi
}

if port_open && banner_ok && ssh_lands && on_target; then
  confirm_door
  echo "door ${ENV}: already open, ssh lands on ${TARGET}"
else
  if port_open && ! ours; then
    echo "door-open: port ${PORT} ${landed:+lands on ${landed}, not on ${TARGET}, and }is held by a session this script did not open. Close that session, then open door ${ENV} again." >&2
    exit 1
  fi
  # A listening port whose ssh does not land is a timed-out session holding the
  # port. Kill ours before re-opening, or the new session cannot bind.
  if port_open; then
    echo "door ${ENV}: stale session on ${PORT}, replacing it"
    close_own || exit 1
  fi
  open_door
  # A fresh session can hold the port and still pass nothing through. Close
  # it and open one more, once; then a silent door is a refusal, not a hang.
  if ! banner_ok; then
    echo "door ${ENV}: port ${PORT} is listening but no SSH banner came through within ${BANNER_TIMEOUT}s; closing that session and opening a fresh one"
    close_own || exit 1
    open_door
    if ! banner_ok; then
      echo "door-open: GB-006: door ${ENV} did not open: port ${PORT} listens but no SSH banner came through within ${BANNER_TIMEOUT}s, twice (a fresh session each time). The SSM hop holds the port and nothing answers behind it; check that the door peer is a connected peer of the ${ENV} mesh (docs/design/env-doors.md). Last output:" >&2
      tail -5 "$LOGFILE" >&2
      close_own
      exit 1
    fi
  fi
  for _ in $(seq 1 15); do ssh_lands && break; sleep 1; done
  if ! ssh_lands; then
    echo "door ${ENV}: port ${PORT} is listening but ssh does not land on ${TARGET}." >&2
    echo "            The SSM hop worked and the mesh hop did not — check that the door" >&2
    echo "            peer is still a connected peer of the ${ENV} mesh before blaming the host." >&2
    tail -5 "$LOGFILE" >&2
    exit 1
  fi
  if ! on_target; then
    echo "door-open: a fresh door ${ENV} lands on ${landed:-a host that gives no name}, not on ${TARGET}; closing it. Check the address doors.yaml gives ${TARGET}." >&2
    close_own
    exit 1
  fi
  confirm_door
  echo "door ${ENV}: OPEN, ssh lands on ${TARGET}"
fi

TARGET_GROUP="${ENV//-/_}_hosts"
cat <<EOF

  interactive:
    ssh -p ${PORT} -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null ${USER_}@127.0.0.1

  another peer in ${ENV} (jumped through ${TARGET}):
    ssh -o ProxyJump=${USER_}@127.0.0.1:${PORT} ${USER_}@<peer-mesh-ip>

  host-level play (no site group_vars):
    cd ops/ansible && ansible-playbook -i inventory/doors.ini <play>.yml

  service deploy (templates from group_vars — base inventory FIRST):
    cd ops/ansible && OBJC_DISABLE_INITIALIZE_FORK_SAFETY=YES \\
      aws-vault exec ${AWS_PROFILE_NAME} --no-session -- ../scripts/ansible-preflight.sh \\
        -i inventory/mgmt-hosts.ini -i inventory/doors-groupvars.ini \\
        <play>.yml -e target=${TARGET_GROUP} 2>&1 | tee /tmp/deploy-${ENV}.log

  Doors idle out at ~20 min. Re-run this script rather than debugging a host:
    ops/scripts/door-open.sh ${ENV} --status
EOF
