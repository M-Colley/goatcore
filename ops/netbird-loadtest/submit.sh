#!/usr/bin/env bash
# ops/netbird-loadtest/submit.sh — fill the two job templates and hand them to
# the job relay that reaches the load-test hosts.
#
# Usage: submit.sh <job name> <goatcore commit> <stack addr> <peers addr> "<label>:<peers/run.sh options>[;...]" [max_s per run]
# Env:   SUBMIT  the relay's submit command (it takes <job name> <script>)
#        HEADER_STACK, HEADER_PEERS  optional line put after the shebang of each
#        job, for a relay that picks its host from a comment line
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
[ $# -ge 5 ] || { sed -n '/^# Usage/,/^# Env/p' "$0" >&2; exit 2; }
id="$1" ref="$2" sa="$3" pa="$4" runs="$5" max="${6:-3600}"
: "${SUBMIT:?set SUBMIT to the relay submit command}"
tmp="$(mktemp -d)"
for side in stack peers; do
  sed -e "s|__GOATCORE_REF__|$ref|" -e "s|__STACK_ADDR__|$sa|" -e "s|__PEERS_ADDR__|$pa|" \
      -e "s|__RUNS__|$runs|" -e "s|__MAX_S__|$max|" "$here/jobs/$side-job.sh" > "$tmp/$side.body"
  hv="HEADER_$(echo "$side" | tr '[:lower:]' '[:upper:]')"
  { head -1 "$tmp/$side.body"; [ -z "${!hv:-}" ] || echo "${!hv}"; tail -n +2 "$tmp/$side.body"; } > "$tmp/$side.sh"
  $SUBMIT "$id-$side" "$tmp/$side.sh"
done
rm -rf "$tmp"
