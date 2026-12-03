#!/usr/bin/env bash
# two-goatnets.sh: two goatnets in VMs on one machine, each stood up whole by
# ops/e2e/vm/founder.sh, with one wire between their two boxes. It is the environment
# for a peering between two goatnets that were stood up apart (gate rows B9 and C2's
# tutorial 3, as fallback runs: synthetic goatnets on one machine, driven by one
# party, not two standing goatnets run by two).
#
#   two-goatnets.sh --work DIR --image GOATLITE.qcow2 --record DIR [--keep]
#                   [--names A,B] [--port-base N]
#
# DIR/laptop.qcow2 (with laptop-key, laptop-key.pub, laptop-admin.pub, laptop-commit)
# is `ops/vm-image/zero-saas/lab.sh prepare-laptop --work DIR`'s controller. Each
# goatnet gets its own copy-on-write overlay of it, so each has its own checkout,
# secrets posture and goat context: nothing is shared between the two but the wire.
#
# The goatnets are zagros and pasture unless --names says otherwise. Each runs
# founder.sh --phase-11-stand-in --joiner-site beta --keep, at the same time, on its own
# ports: each goatnet is its founder's site and a joined site, beta, whose first core is the
# node (a second core at the founder's own site would be its standby, GB-440).
#   goatnet i (0, 1)   laptop SSH  N + 1 + i     LAN segment  10*N + 1 + i
#                      box wire    local 10*N + 20 + i, remote 10*N + 21 - i
#                      box address 192.0.2.(1 + i)/24 on wire0, no route
# N is --port-base (default 2400). Then each box pings the other over the wire.
#
# Without --keep, the four VMs are stopped by their recorded pids at the end. With it,
# they stay up, and the record's kept.txt names how to reach each laptop and the pids.
#
# Writes <record>/<name>/ (founder.sh's record for each) and <record>/result.json.
# Exit 0 when both founders passed and the wire carries both ways; 1 otherwise; 2 for a
# usage error. FOUNDER_SH names the founder script (default: the one beside this file).
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
FOUNDER="${FOUNDER_SH:-$HERE/founder.sh}"
WORK=""; IMAGE=""; RECORD=""; KEEP=0; NAMES="zagros,pasture"; BASE=2400
while [ $# -gt 0 ]; do
  case "$1" in
    --work) WORK="${2:-}"; shift 2 ;;
    --image) IMAGE="${2:-}"; shift 2 ;;
    --record) RECORD="${2:-}"; shift 2 ;;
    --keep) KEEP=1; shift ;;
    --names) NAMES="${2:-}"; shift 2 ;;
    --port-base) BASE="${2:-}"; shift 2 ;;
    -h|--help) sed -n '2,30p' "$0"; exit 0 ;;
    *) echo "two-goatnets: unknown argument $1" >&2; exit 2 ;;
  esac
done
die() { echo "two-goatnets: $*" >&2; exit 2; }
[ -n "$WORK" ] && [ -f "$WORK/laptop.qcow2" ] || die "--work holds laptop.qcow2 (ops/vm-image/zero-saas/lab.sh prepare-laptop --work DIR)"
[ -n "$IMAGE" ] && [ -f "$IMAGE" ] || die "--image names the goatlite image (ops/vm-image/build.sh)"
[ -n "$RECORD" ] || die "--record names the directory for the run's record"
printf '%s' "$BASE" | grep -Eqx '[0-9]{4}' && [ "$BASE" -ge 1100 ] && [ "$BASE" -le 6500 ] || die "--port-base is a number from 1100 to 6500: $BASE"
A="${NAMES%%,*}"; B="${NAMES#*,}"
for n in "$A" "$B"; do printf '%s' "$n" | grep -Eqx '[a-z][a-z0-9]{1,15}' || die "--names is two goatnet names, lowercase letters and digits: $NAMES"; done
[ "$A" != "$B" ] || die "--names gives two different names: $NAMES"
command -v qemu-img >/dev/null || die "qemu-img is needed"
WORK="$(cd "$WORK" && pwd)"; mkdir -p "$RECORD"; RECORD="$(cd "$RECORD" && pwd)"

SSH_O=(-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR -o ConnectTimeout=10)
NETS=("$A" "$B"); RCS=(); PIDS_OF=(); WIRE_OK=()
port() { echo $((BASE + 1 + $1)); }

# Each goatnet's own work folder: an overlay of the controller, and its keys.
for i in 0 1; do
  n="${NETS[$i]}"; w="$WORK/$n"; mkdir -p "$w"
  [ -f "$w/laptop.qcow2" ] || qemu-img create -q -f qcow2 -F qcow2 -b "$WORK/laptop.qcow2" "$w/laptop.qcow2"
  cp -p "$WORK"/laptop-key "$WORK"/laptop-key.pub "$WORK"/laptop-admin.pub "$WORK"/laptop-commit "$w/"
done

# Both founders at once, each on its own ports, segment and wire end.
BG=()
for i in 0 1; do
  n="${NETS[$i]}"
  echo "start $n: laptop port $(port "$i"), segment $((10 * BASE + 1 + i)), wire 192.0.2.$((1 + i))/24"
  FOUNDER_NET="$n" FOUNDER_SSH_PORT="$(port "$i")" FOUNDER_SEGMENT_PORT=$((10 * BASE + 1 + i)) \
    FOUNDER_BOX_WIRE="$((10 * BASE + 20 + i)):$((10 * BASE + 21 - i)) 192.0.2.$((1 + i))/24" \
    bash "$FOUNDER" --work "$WORK/$n" --image "$IMAGE" --record "$RECORD/$n" --phase-11-stand-in --joiner-site beta --keep \
    > "$RECORD/$n.log" 2>&1 &
  BG+=("$!")
done
for i in 0 1; do
  rc=0; wait "${BG[$i]}" || rc=$?; RCS+=("$rc")
  PIDS_OF+=("$(grep -o 'pids [0-9 ]*' "$RECORD/${NETS[$i]}.log" | tail -1 | cut -d' ' -f2-)")
  echo "$([ "$rc" = 0 ] && echo PASS || echo FAIL) founder ${NETS[$i]} (exit $rc)"
done

# The wire, each way: the box at 192.0.2.(1+i) reaches the other's.
for i in 0 1; do
  ok=false
  if [ "${RCS[0]}" = 0 ] && [ "${RCS[1]}" = 0 ]; then
    if ssh "${SSH_O[@]}" -i "$WORK/${NETS[$i]}/laptop-key" -p "$(port "$i")" lab@127.0.0.1 \
      "ssh -o BatchMode=yes -o ConnectTimeout=10 ubuntu@10.88.0.2 'ping -c 3 -W 2 -I wire0 192.0.2.$((2 - i))'" > "$RECORD/wire-${NETS[$i]}.log" 2>&1; then ok=true; fi
  fi
  WIRE_OK+=("$ok")
  echo "$([ "$ok" = true ] && echo PASS || echo FAIL) wire from ${NETS[$i]}'s box to 192.0.2.$((2 - i))"
done

if [ "$KEEP" = 1 ]; then
  for i in 0 1; do echo "${NETS[$i]}: ssh -i $WORK/${NETS[$i]}/laptop-key -p $(port "$i") lab@127.0.0.1 (pids ${PIDS_OF[$i]:-none})"; done > "$RECORD/kept.txt"
  cat "$RECORD/kept.txt"
else
  # shellcheck disable=SC2086 # each entry is a list of pids
  for i in 0 1; do [ -z "${PIDS_OF[$i]}" ] || kill ${PIDS_OF[$i]} 2>/dev/null || true; done
fi

passed=false
[ "${RCS[0]}" = 0 ] && [ "${RCS[1]}" = 0 ] && [ "${WIRE_OK[0]}" = true ] && [ "${WIRE_OK[1]}" = true ] && passed=true
python3 - "$RECORD/result.json" "$passed" "$A" "${RCS[0]}" "${WIRE_OK[0]}" "$B" "${RCS[1]}" "${WIRE_OK[1]}" "$(cat "$WORK/laptop-commit" 2>/dev/null || true)" <<'PY'
import json, sys
out, passed, a, arc, aw, b, brc, bw, commit = sys.argv[1:10]
json.dump({
    "passed": passed == "true",
    "commit": commit,
    "fallback": "two synthetic goatnets in VMs on one machine, driven by one party; not two standing goatnets",
    "goatnets": [
        {"name": a, "founder_exit": int(arc), "wire_to_other": aw == "true", "wire_address": "192.0.2.1/24"},
        {"name": b, "founder_exit": int(brc), "wire_to_other": bw == "true", "wire_address": "192.0.2.2/24"},
    ],
}, open(out, "w"), indent=2)
PY
echo "result: $([ "$passed" = true ] && echo PASS || echo FAIL) ($RECORD/result.json)"
[ "$passed" = true ]
