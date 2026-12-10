#!/usr/bin/env bash
# site-tunnel-watch.sh — write, per declared host-site peer, whether this
# founder has a tunnel to it and since when it has not.
#
# Env (from /etc/goat/site-tunnel-watch.env):
#   STW_PEERS         space-separated NetBird peer names (FQDN first label)
#   STW_TEXTFILE_DIR  node_exporter textfile directory
#   STW_STATE_DIR     keeps the first-seen-down time per peer across runs, and
#                     last-run.txt, the last run's report (also in the journal)
#
# Metrics:
#   goat_site_peer_tunnel_connected{peer}            1 connected, 0 not
#   goat_site_peer_tunnel_down_seconds{peer}         0 when connected
#   goat_site_tunnel_watch_last_run_timestamp_seconds
#
# Exit 0 = every peer connected, 1 = at least one not (the finding, not a
# crash), 2 = netbird status could not be read.
set -u
peers=${STW_PEERS:-}
dir=${STW_TEXTFILE_DIR:?STW_TEXTFILE_DIR unset}
state=${STW_STATE_DIR:-/var/lib/site-tunnel-watch}
mkdir -p "$state"
json=$(netbird status --json 2>/dev/null) || { echo "site-tunnel-watch: netbird status failed" >&2; exit 2; }
now=$(date +%s)
tmp=$(mktemp "$dir/.site_tunnel_watch.XXXXXX")
{
  echo "# HELP goat_site_peer_tunnel_connected 1 when this founder has a tunnel to the declared host-site peer."
  echo "# TYPE goat_site_peer_tunnel_connected gauge"
  echo "# HELP goat_site_peer_tunnel_down_seconds Seconds since this founder last saw a tunnel to the peer (0 when connected)."
  echo "# TYPE goat_site_peer_tunnel_down_seconds gauge"
} > "$tmp"
rc=0
report=$(mktemp "$state/.last-run.XXXXXX")
echo "site-tunnel-watch $(date -u -d "@$now" +%Y-%m-%dT%H:%M:%SZ 2>/dev/null || date -u +%Y-%m-%dT%H:%M:%SZ)" > "$report"
for p in $peers; do
  st=$(printf '%s' "$json" | python3 -c '
import json,sys
want=sys.argv[1]
d=json.load(sys.stdin)
for x in d.get("peers",{}).get("details",[]):
  if x.get("fqdn","").split(".")[0]==want:
    print(x.get("status","")); break
else: print("absent")' "$p")
  if [ "$st" = "Connected" ]; then
    up=1; down=0; rm -f "$state/$p.down-since"
  else
    up=0; rc=1
    [ -f "$state/$p.down-since" ] || echo "$now" > "$state/$p.down-since"
    down=$(( now - $(cat "$state/$p.down-since") ))
  fi
  echo "goat_site_peer_tunnel_connected{peer=\"$p\",status=\"$st\"} $up" >> "$tmp"
  echo "goat_site_peer_tunnel_down_seconds{peer=\"$p\"} $down" >> "$tmp"
  echo "site-tunnel-watch: $p $st down_s=$down" | tee -a "$report"
done
echo "# TYPE goat_site_tunnel_watch_last_run_timestamp_seconds gauge" >> "$tmp"
echo "goat_site_tunnel_watch_last_run_timestamp_seconds $now" >> "$tmp"
chmod 0644 "$tmp"
mv -f "$tmp" "$dir/site_tunnel_watch.prom"
chmod 0644 "$report"
mv -f "$report" "$state/last-run.txt"
exit $rc
