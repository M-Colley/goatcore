#!/usr/bin/env bash
# controller-facts.sh: the machine a stand-up runs from, as one measured input
# (docs/design/goatbuilder-speed.md, "The controller as a measured input").
# Both avenues run it when a run starts and write its first line into the
# run's timings file, so a slow run can be told from a slow product.
#
#   controller-facts.sh
#
# Line 1: cores=<n> load1=<x> load5=<y> load15=<z> mem_available_mb=<m>
#         (a value that cannot be read is "unknown")
# Line 2, only when the controller would slow the run:
#         warn: <why>
# It warns when the one-minute load is above 75% of the cores, or when less
# than 1024 MB of memory is available. Exit 0 always: it measures, it never
# stops a run. Linux and macOS (where the memory is not read); bash 3.2.
# goatbuilder reads the same facts in process (crates/goatbuilder/src/controller.rs). GOAT_CONTROLLER_PROC names another
# directory to read loadavg and meminfo from on Linux (the tests use it).
set -u
cores=""; load1=""; load5=""; load15=""; mem=""
case "$(uname -s)" in
  Linux)
    proc="${GOAT_CONTROLLER_PROC:-/proc}"
    # The online processors, as getconf _NPROCESSORS_ONLN counts them.
    cores="$(grep -c '^processor[[:space:]]*:' "$proc/cpuinfo" 2>/dev/null || true)"
    [ "$cores" != 0 ] || cores=""
    if [ -r "$proc/loadavg" ]; then read -r load1 load5 load15 _ < "$proc/loadavg"; fi
    mem="$(awk '/^MemAvailable:/ {printf "%d", $2 / 1024}' "$proc/meminfo" 2>/dev/null || true)"
    ;;
  Darwin)
    cores="$(sysctl -n hw.ncpu 2>/dev/null || true)"
    # vm.loadavg reads "{ 1.23 1.10 1.05 }".
    read -r load1 load5 load15 _ <<EOF
$(sysctl -n vm.loadavg 2>/dev/null | tr -d '{}')
EOF
    ;;
esac
printf 'cores=%s load1=%s load5=%s load15=%s mem_available_mb=%s\n' \
  "${cores:-unknown}" "${load1:-unknown}" "${load5:-unknown}" "${load15:-unknown}" "${mem:-unknown}"
why=""
if [ -n "$cores" ] && [ -n "$load1" ] && awk -v l="$load1" -v c="$cores" 'BEGIN {exit !(c > 0 && l > 0.75 * c)}'; then
  why="the one-minute load is $load1 on $cores cores (above 75%): each step's start-up and every task wait for the controller"
fi
if [ -n "$mem" ] && [ "$mem" -lt 1024 ] 2>/dev/null; then
  why="${why:+$why; }only $mem MB of memory is available (under 1024 MB): Ansible's workers may swap"
fi
[ -z "$why" ] || printf 'warn: %s\n' "$why"
exit 0
