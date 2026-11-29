#!/usr/bin/env bash
# node-diag.sh: what a joining node's data plane looked like when a late join-node
# phase failed, read on the node before the VMs are torn down (founder.sh pipes this
# to `bash -s` over ssh and keeps the output in the run's record).
#
# Read only, and every probe is bounded: it never stops on a failed command, so the
# record holds whatever could be read. Sections: the containers (start time and
# restart count for the router), the router's recent log, timed probes of its REST
# admin paths, the zenoh units and their journal, and the listeners.
#
# A router's config, its log and its journal can hold credentials, so everything
# this prints goes through redact() first: the value of any key whose name says
# password, passwd, token, secret, private, key or authorization is replaced, as
# is any private-key block. Key names decide, never the values.
set -u
redact() {
  sed -E \
    -e 's/(bearer[[:space:]]+)[^[:space:]"]+/\1<redacted>/Ig' \
    -e 's/(("|\x27)?[A-Za-z0-9_.-]*(password|passwd|token|secret|private|key|authorization)[A-Za-z0-9_.-]*("|\x27)?[[:space:]]*[:=][[:space:]]*)("[^"]*"|\x27[^\x27]*\x27|[^[:space:],}]+)/\1<redacted>/Ig' \
    -e '/-----BEGIN [A-Z ]*PRIVATE KEY-----/,/-----END [A-Z ]*PRIVATE KEY-----/c\
<redacted private key block>'
}
main() {
REST_PORT="${1:-8000}"
SINCE="${2:-20 minutes ago}"
section() { printf '\n=== %s ===\n' "$1"; }
run() { timeout 20 "$@" 2>&1 || printf '(exit %s: %s)\n' "$?" "$*"; }

section "when"
run date -u +%FT%TZ
run cat /proc/loadavg

section "containers"
run sudo docker ps -a --format '{{.Names}}\t{{.Status}}\t{{.Ports}}'

routers="$(sudo docker ps -a --format '{{.Names}}' 2>/dev/null | grep -- '-zenoh-router$' || true)"
[ -n "$routers" ] || echo "(no container named *-zenoh-router)"
for r in $routers; do
  section "router $r: state"
  run sudo docker inspect --format 'started={{.State.StartedAt}} status={{.State.Status}} restarts={{.RestartCount}} created={{.Created}}' "$r"
  section "router $r: log, last 150 lines"
  run sudo docker logs --since "$SINCE" --tail 150 "$r"
done

section "REST probes (curl, 5 s each)"
for path in /@/local/router /@/local/router/config; do
  printf '%s ' "$path"
  run curl -s -o /dev/null -w '%{http_code} %{time_total}s\n' --max-time 5 "http://127.0.0.1:$REST_PORT$path"
done

section "zenoh units"
run systemctl list-units --all --no-legend '*zenoh*'
section "zenoh units: journal"
run sudo journalctl --since "$SINCE" --no-pager -o short-iso -u '*zenoh*'

section "listeners"
run sudo ss -ltnp
}
main "$@" 2>&1 | redact
