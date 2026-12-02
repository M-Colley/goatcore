#!/usr/bin/env bash
# tap-run.sh: one bench session of gate row J22 (docs/design/goatbuilder-v1-gate.md), in one mode.
#
#   tap-run.sh --mode inline|listen --tap <user@address> --far <user@address> --to <address:port>
#              --record <dir> [--minutes N] [--rate N] [--ports "eth0 eth1"] [--min-outage S]
#
# The tap machine (--tap), built by goatbuilder, sits on a link between this machine (the
# source) and the far end (--far). Inline, the link crosses the tap machine; listen, a
# fail-open tap device carries the link and the tap machine receives its copy.
#
#   1. Starts the far end's count (ops/e2e/bench/tap-feed.py sink) over ssh, listening at
#      --to's port.
#   2. Sends a steady numbered UDP feed to --to for --minutes (tap-feed.py send).
#   3. A third of the way in, prints "POWER CYCLE NOW": the operator pulls the tap machine's
#      power and presses Enter; then prints "RESTORE": the operator restores it and presses
#      Enter. Nothing else is touched.
#   4. When the feed ends, reads the far end's count, and the tap machine's recording of the
#      feed per port (ops/e2e/vm/tap-count.py over ssh, as root).
#   5. Judges the run (tap-feed.py judge) and ends with its PASS (exit 0) or FAIL (exit 1).
#      2 for a run that could not be made.
#
# The record directory keeps sent.json, received.json, recorded.txt, outage.txt (the times
# the operator pressed Enter) and judge.txt. ssh is TAP_RUN_SSH when set (a test's stand-in).
set -eu

HERE="$(cd "$(dirname "$0")" && pwd)"
FEED="$HERE/tap-feed.py"
COUNT="$HERE/../vm/tap-count.py"
SSH="${TAP_RUN_SSH:-ssh}"

usage() {
  sed -n '2,6p' "$0" | sed 's/^# \{0,1\}//' >&2
  exit 2
}

mode="" tap="" far="" to="" record="" minutes=10 rate=50 ports="eth0 eth1" min_outage=5
while [ $# -gt 0 ]; do
  case "$1" in
    --mode) mode="${2:-}"; shift 2 ;;
    --tap) tap="${2:-}"; shift 2 ;;
    --far) far="${2:-}"; shift 2 ;;
    --to) to="${2:-}"; shift 2 ;;
    --record) record="${2:-}"; shift 2 ;;
    --minutes) minutes="${2:-}"; shift 2 ;;
    --rate) rate="${2:-}"; shift 2 ;;
    --ports) ports="${2:-}"; shift 2 ;;
    --min-outage) min_outage="${2:-}"; shift 2 ;;
    -h|--help) usage ;;
    *) echo "tap-run: unknown argument $1" >&2; usage ;;
  esac
done
case "$mode" in inline|listen) ;; *) echo "tap-run: --mode is inline or listen" >&2; usage ;; esac
[ -n "$tap" ] && [ -n "$far" ] && [ -n "$to" ] && [ -n "$record" ] || usage
port="${to##*:}"
case "$port" in ''|*[!0-9]*) echo "tap-run: --to is address:port, not $to" >&2; exit 2 ;; esac
for w in $ports; do
  case "$w" in *[!A-Za-z0-9._-]*) echo "tap-run: a port name is letters, digits, '.', '_', '-': $w" >&2; exit 2 ;; esac
done
case "$minutes$rate$min_outage" in *[!0-9.]*) echo "tap-run: --minutes, --rate and --min-outage are numbers" >&2; exit 2 ;; esac

mkdir -p "$record"
[ -z "$(ls -A "$record")" ] || { echo "tap-run: $record is not empty; each run gets its own record" >&2; exit 2; }
run="${TAP_RUN_ID:-$(od -An -N8 -tx1 /dev/urandom | tr -d ' \n')}"
case "$run" in *[!0-9a-f]*|'') echo "tap-run: a run id is 16 hex digits" >&2; exit 2 ;; esac
[ "${#run}" = 16 ] || { echo "tap-run: a run id is 16 hex digits" >&2; exit 2; }
margin="${TAP_RUN_MARGIN:-20}"
start_wait=3  # the far end's count starts before the feed does
case "$margin" in ''|*[!0-9]*) echo "tap-run: TAP_RUN_MARGIN is whole seconds" >&2; exit 2 ;; esac
seconds="$(python3 -c "print(int(float('$minutes') * 60))")"
remote_out="/tmp/goat-tap-feed-$run.json"
now() { date -u +%Y-%m-%dT%H:%M:%SZ; }

echo "tap-run: $mode, run $run, $minutes min at $rate/s to $to; record $record"
echo "run $run mode $mode started $(now)" > "$record/outage.txt"

# 1. The far end's count, for the feed's length and the margin.
"$SSH" "$far" "python3 - sink --listen 0.0.0.0:$port --run $run --out $remote_out --seconds $((seconds + start_wait + margin))" \
  < "$FEED" > "$record/sink.log" 2>&1 &
sink_pid=$!
sleep "$start_wait"
kill -0 "$sink_pid" 2>/dev/null || { echo "tap-run: the far end's count did not start (record/sink.log):" >&2; cat "$record/sink.log" >&2; exit 2; }

# 2. The feed.
python3 "$FEED" send --to "$to" --rate "$rate" --seconds "$seconds" --run "$run" --out "$record/sent.json" \
  > "$record/send.log" 2>&1 &
send_pid=$!

# 3. The power cycle, by the operator.
sleep "$((seconds / 3))"
echo "POWER CYCLE NOW: pull the tap machine's power, then press Enter"
read -r _ || true
echo "power off $(now)" >> "$record/outage.txt"
echo "RESTORE: restore the tap machine's power, then press Enter"
read -r _ || true
echo "power on $(now)" >> "$record/outage.txt"
echo "tap-run: waiting for the feed to end"

wait "$send_pid" || { echo "tap-run: the feed failed (record/send.log)" >&2; exit 2; }
wait "$sink_pid" || { echo "tap-run: the far end's count failed (record/sink.log)" >&2; exit 2; }
echo "feed ended $(now)" >> "$record/outage.txt"

# 4. What arrived, and what the tap machine recorded.
"$SSH" "$far" "cat $remote_out && rm -f $remote_out" > "$record/received.json" \
  || { echo "tap-run: the far end's count could not be read" >&2; exit 2; }
# shellcheck disable=SC2086 # the port names are checked words, one argument each
"$SSH" "$tap" "sudo systemctl kill -s USR2 'goatrope-record@*' 2>/dev/null; sleep 2; sudo python3 - $run $ports" \
  < "$COUNT" > "$record/recorded.txt" 2>&1 \
  || { echo "tap-run: the tap machine's recording could not be counted (record/recorded.txt)" >&2; exit 2; }
recorded="$(sed -n 's/^port [^ ]* seqs: //p' "$record/recorded.txt" | grep -v '^none$' | paste -sd, - || true)"
[ -n "$recorded" ] || recorded=none

# 5. The pass reading.
set +e
python3 "$FEED" judge --mode "$mode" --sent "$record/sent.json" --received "$record/received.json" \
  --recorded "$recorded" --min-outage "$min_outage" | tee "$record/judge.txt"
rc=${PIPESTATUS[0]}
set -e
echo "tap-run: $mode $( [ "$rc" = 0 ] && echo PASS || echo FAIL ) (exit $rc); record $record"
exit "$rc"
