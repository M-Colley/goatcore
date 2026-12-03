#!/usr/bin/env bash
# lib/edgekill.sh: the two-driver scenario's kill of an edge half (gate row B10,
# docs/design/federation-two-drivers.md, "The scenario that proves it": a run killed during an
# edge half and started again with --from on the same machine finishes).
#
#   td_kill_resume CONTAINER PARTNER WAYFILE MARK ARGV...
#
# Runs the edge driver's ARGV (its --side edge command, with -o json) in CONTAINER in a process
# group of its own, waits until a process of that group matches MARK (the play the edge half
# runs, e.g. ansible-playbook), kills that group alone (by the id it recorded, never by name),
# and checks the killed run printed no way back. Then it runs the same ARGV again on the same
# machine and writes its report to WAYFILE. Exit 0 only when the kill landed during the edge
# half and the second run ended 0.
# TD_KILL_PIDFILE: where the group id is written in the container (default /tmp/td-kill.pgid).
# TD_KILL_WAIT: seconds to wait for MARK (default 600).

# A process of group $1 whose command line holds $2, read from /proc (the host image has python3,
# not procps).
TD_KILL_FIND="$(cat <<'PY'
import os, sys
pg, mark = sys.argv[1], sys.argv[2]
for p in os.listdir("/proc"):
    if not p.isdigit():
        continue
    try:
        f = open(f"/proc/{p}/stat").read().rsplit(")", 1)[1].split()
        cmd = open(f"/proc/{p}/cmdline", "rb").read().replace(b"\0", b" ").decode(errors="replace")
    except (OSError, IndexError):
        continue
    if f[2] == pg and mark in cmd:
        sys.exit(0)
sys.exit(1)
PY
)"
export TD_KILL_FIND

td_kill_resume() {
  local c="$1" them="$2" way="$3" mark="$4"; shift 4
  local pidf="${TD_KILL_PIDFILE:-/tmp/td-kill.pgid}" wait_s="${TD_KILL_WAIT:-600}" i=0 pg="" bg rc
  local -a ex=(docker exec -e "FED_WORK=/var/lib/goat-federation/$them" -e HOME=/root -w /opt/goat "$c")
  docker exec "$c" rm -f "$pidf"
  # The edge half, in a session of its own: sh writes its own id (the group's) and becomes the command.
  # shellcheck disable=SC2016 # $$ and $@ are the inner shell's
  "${ex[@]}" setsid -w sh -c 'echo $$ > "$0"; exec "$@"' "$pidf" "$@" -o json > "$way.killed" 2>&1 &
  bg=$!
  while [ "$i" -lt "$wait_s" ]; do
    pg="$(docker exec "$c" cat "$pidf" 2>/dev/null || true)"
    if [ -n "$pg" ] && docker exec "$c" python3 -c "$TD_KILL_FIND" "$pg" "$mark" >/dev/null 2>&1; then break; fi
    if ! kill -0 "$bg" 2>/dev/null; then pg=""; break; fi
    sleep 1; i=$((i + 1))
  done
  case "$pg" in ''|*[!0-9]*)
    rc=0; wait "$bg" || rc=$?
    echo "the edge half ended (rc $rc) before a process matching '$mark' was seen: nothing was killed"
    tail -c 1500 "$way.killed"
    return 1 ;;
  esac
  docker exec "$c" python3 -c 'import os, sys; os.killpg(int(sys.argv[1]), 9)' "$pg" || true
  rc=0; wait "$bg" || rc=$?
  if python3 "${TD_HANDOFF:-$(dirname "${BASH_SOURCE[0]}")/handoff.py}" wayback "$way.killed" >/dev/null 2>&1; then
    echo "the run was not killed in time: it printed its way back (rc $rc)"
    return 1
  fi
  echo "killed the edge half's process group $pg while '$mark' ran (its run ended rc $rc, no way back); running it again"
  rc=0; "${ex[@]}" "$@" -o json > "$way" || rc=$?
  tail -c 2000 "$way"
  [ "$rc" = 0 ] || { echo "the edge half run again ended rc $rc"; return 1; }
  echo "the edge half run again finished"
}
