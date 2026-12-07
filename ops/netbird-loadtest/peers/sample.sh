#!/usr/bin/env bash
# ops/netbird-loadtest/peers/sample.sh <out> <n> <interval_s> <netbird> <socket dir>
# Sample every peer until killed: one peers.tsv row per peer per interval, and
# one ping.tsv row per probed pair (10 random pairs per interval, 3 pings each
# over the overlay). Bounded: 50 peers at 30 s for 30 min is 3000 rows.
#
# peers.tsv: t, peer, connected peers, peers in its map, the oldest WireGuard
# handshake among its connected peers in seconds (-1 none), connected peers
# whose handshake is older than 180 s (WireGuard rekeys every 120 s, so these
# missed a rekey), connected peers reporting quantum resistance, bytes and
# drops of its shaped uplink.
set -u
out="$1" n="$2" iv="$3" nb="$4" runs="$5"
echo -e "t\tpeer\tconnected\ttotal\tmax_hs_age_s\tstale_hs\tqr\tuplink_bytes\tuplink_drops\toverlay_ip" > "$out/peers.tsv"
echo -e "t\tsrc\tdst\tsent\treceived" > "$out/ping.tsv"
declare -a ip
while :; do
  t=$(date +%s)
  for i in $(seq 1 "$n"); do
    js="$(sudo -n timeout 10 "$nb" status --json --daemon-addr "unix://$runs/nb$i.sock" 2>/dev/null || true)"
    tc="$(sudo -n ip netns exec "pqc$i" tc -s qdisc show dev "pqcp$i" 2>/dev/null | awk '/Sent/{print $2"\t"$7; exit}' | tr -d ',')"
    row="$(printf '%s' "$js" | python3 -c '
import sys, json, datetime
try:
    d = json.load(sys.stdin)
except Exception:
    print("0\t0\t-1\t0\t0\t-"); sys.exit()
p = d.get("peers") or {}
det = p.get("details") or []
now = datetime.datetime.now(datetime.timezone.utc)
ages, stale, qr = [], 0, 0
for x in det:
    if str(x.get("status","")).lower() != "connected":
        continue
    hs = x.get("lastWireguardHandshake") or ""
    try:
        h = datetime.datetime.fromisoformat(hs.replace("Z", "+00:00"))
        if h.year > 2000:
            a = (now - h).total_seconds(); ages.append(a)
            if a > 180: stale += 1
    except Exception:
        pass
    if x.get("quantumResistance"): qr += 1
ipa = (d.get("netbirdIp") or "-").split("/")[0]
print("\t".join(str(v) for v in (p.get("connected", 0), p.get("total", 0), int(max(ages)) if ages else -1, stale, qr, ipa)))
')"
    c="$(echo "$row" | cut -f1-5)"; ipa="$(echo "$row" | cut -f6)"
    ip[$i]="$ipa"
    echo -e "$t\t$i\t$c\t${tc:-0	0}\t$ipa" >> "$out/peers.tsv"
  done
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    s=$(( RANDOM % n + 1 )); d=$(( RANDOM % n + 1 )); [ "$s" = "$d" ] && continue
    dst="${ip[$d]:--}"; [ "$dst" = "-" ] && continue
    rc="$(sudo -n ip netns exec "pqc$s" ping -q -c 3 -i 0.2 -W 1 "$dst" 2>/dev/null | awk '/transmitted/{print $1"\t"$4}')"
    echo -e "$t\t$s\t$d\t${rc:-3	0}" >> "$out/ping.tsv"
  done
  sleep "$iv"
done
