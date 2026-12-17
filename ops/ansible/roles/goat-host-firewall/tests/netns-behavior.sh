#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
#
# netns-behavior.sh — load each rendered baseline into a throwaway network namespace
# and scan it from every side: the management source, an outsider, the partner's
# endpoint, the tunnel and the mesh. A side sees exactly the ports the profile
# declares for it, the tightening override closes what it names, a loosening admits
# what it names (through a published, DNAT-ed port too), and the managing session
# stays open. Prints each scan as evidence.
#
# Needs root (sudo -n), nft, ip and python3. Never touches the host's own firewall:
# everything happens in namespaces named hfw<pid>*, deleted on exit.
# usage: netns-behavior.sh
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
RENDER="$HERE/../files/goat-host-firewall-render.py"
PROBE="$HERE/probe.py"
FIX="$HERE/fixtures"
H="hfw$$h"; P="hfw$$p"; C="hfw$$c"; Q="hfw$$q"
WORK="$(mktemp -d)"
SERVER_PID=""
PEER_SERVER_PID=""
FAILS=0

log() { printf '[host-firewall/netns] %s\n' "$*"; }

SUDO="sudo -n"
[ "$(id -u)" = 0 ] && SUDO=""
if ! $SUDO true 2>/dev/null; then log "SKIP (needs root or passwordless sudo)"; exit 0; fi
for t in nft ip python3; do
  command -v "$t" >/dev/null 2>&1 || { log "SKIP ($t not on PATH)"; exit 0; }
done

cleanup() {
  [ -n "$SERVER_PID" ] && $SUDO kill "$SERVER_PID" 2>/dev/null || true
  [ -n "$PEER_SERVER_PID" ] && $SUDO kill "$PEER_SERVER_PID" 2>/dev/null || true
  for n in "$H" "$P" "$C" "$Q"; do $SUDO ip netns del "$n" 2>/dev/null || true; done
  rm -rf "$WORK" "${PROBE_ANY:-}"
}
trap cleanup EXIT

inh() { $SUDO ip netns exec "$H" "$@"; }
inp() { $SUDO ip netns exec "$P" "$@"; }

for n in "$H" "$P" "$C" "$Q"; do $SUDO ip netns add "$n"; done
inh ip link set lo up; inp ip link set lo up; $SUDO ip netns exec "$C" ip link set lo up
$SUDO ip netns exec "$Q" ip link set lo up

# veth <name in H> <name in P> <H address> <P address>...
veth() {
  local a="$1" b="$2" ha="$3"; shift 3
  $SUDO ip link add "hfwtmp$$" type veth peer name "hfwtmq$$"
  $SUDO ip link set "hfwtmp$$" netns "$H"; $SUDO ip link set "hfwtmq$$" netns "$P"
  inh ip link set "hfwtmp$$" name "$a"; inp ip link set "hfwtmq$$" name "$b"
  for x in $ha; do inh ip addr add "$x" dev "$a"; done
  for x in "$@"; do inp ip addr add "$x" dev "$b"; done
  inh ip link set "$a" up; inp ip link set "$b" up
}
veth eth0 out0 "198.51.100.1/24 192.0.2.1/24 203.0.113.1/24" \
  198.51.100.10/24 192.0.2.10/24 192.0.2.20/24 203.0.113.9/24
veth wg-fed0 tun0 169.254.10.1/31 169.254.10.0/31
veth ipsec-xab tun1 169.254.11.1/31 169.254.11.0/31
veth wt0 mesh0 100.127.0.1/24 100.127.0.9/24

# A container behind a published port: C holds 10.99.0.2:80, H DNATs tcp 9000 to it.
$SUDO ip link add "hfwtmp$$" type veth peer name "hfwtmq$$"
$SUDO ip link set "hfwtmp$$" netns "$H"; $SUDO ip link set "hfwtmq$$" netns "$C"
inh ip link set "hfwtmp$$" name docker0; $SUDO ip netns exec "$C" ip link set "hfwtmq$$" name eth0
inh ip addr add 10.99.0.1/24 dev docker0; inh ip link set docker0 up
$SUDO ip netns exec "$C" ip addr add 10.99.0.2/24 dev eth0
$SUDO ip netns exec "$C" ip link set eth0 up
$SUDO ip netns exec "$C" ip route add default via 10.99.0.1
inh sysctl -qw net.ipv4.ip_forward=1
inh nft -f - <<'NFT'
table ip hfw_docker_like {
  chain prerouting {
    type nat hook prerouting priority dstnat; policy accept;
    tcp dport 9000 dnat to 10.99.0.2:80
  }
}
NFT
$SUDO ip netns exec "$C" python3 "$PROBE" serve tcp:80 >/dev/null 2>&1 &

TCP="tcp:22,80,443,7447,7448,8000,8443,9000,9100"
UDP="udp:500,4500,5353,51820,51821"
inh python3 "$PROBE" serve tcp:22,80,443,7447,7448,8000,8443,9100 "$UDP" > "$WORK/serve.out" 2>&1 &
SERVER_PID=$!
for _ in 1 2 3 4 5 6 7 8 9 10; do grep -q ready "$WORK/serve.out" 2>/dev/null && break; sleep 0.3; done

# scan <label> <src> <dst> <expected open ports, space separated>
scan() {
  local label="$1" src="$2" dst="$3" want="$4" got
  got="$(inp python3 "$PROBE" scan "$src" "$dst" "$TCP" "$UDP" | tr '\n' ' ' | sed 's/ $//')"
  if [ "$got" = "$want" ]; then
    log "PASS  $label: open [$got]"
  else
    log "FAIL  $label: open [$got], want [$want]"
    FAILS=$((FAILS + 1))
  fi
}

# load <fixture> [override JSON]
load() {
  local fx="$1" ov="${2:-}"
  if [ -n "$ov" ]; then
    printf '%s' "$ov" > "$WORK/override.json"
    python3 "$RENDER" --input "$FIX/$fx.json" --override "$WORK/override.json" > "$WORK/r.nft"
  else
    python3 "$RENDER" --input "$FIX/$fx.json" > "$WORK/r.nft"
  fi
  inh nft -f "$WORK/r.nft"
  log "loaded $fx${ov:+ with override} ($(tail -n 1 "$WORK/r.nft"))"
  [ "$(inh nft list tables | grep -c 'goat_host_firewall')" = 1 ] || {
    log "FAIL  more than one goat_host_firewall table"; FAILS=$((FAILS + 1)); }
}

log "== edge, wireguard: baseline"
load edge-wireguard
scan "management source"  198.51.100.10 198.51.100.1 "tcp/22"
scan "outsider"           203.0.113.9   203.0.113.1  ""
scan "partner endpoint"   192.0.2.10    192.0.2.1    "udp/51821"
scan "tunnel (wg-fed0)"   169.254.10.0  169.254.10.1 "tcp/7448 tcp/8443"
scan "mesh (wt0)"         100.127.0.9   100.127.0.1  ""
scan "published port, outsider" 203.0.113.9 203.0.113.1 ""
got_lo="$(inh python3 "$PROBE" scan 127.0.0.1 127.0.0.1 tcp:22,7448 | tr '\n' ' ')"
[ "$got_lo" = "tcp/22 tcp/7448 " ] && log "PASS  loopback: open [$got_lo]" || {
  log "FAIL  loopback: open [$got_lo]"; FAILS=$((FAILS + 1)); }

log "== edge, wireguard: tightening override"
load edge-wireguard '{"icmp-echo": {"drop": true}, "wg-fed0/tunnel-extra": {"drop": true}, "ssh-management": {"interface": "eth0"}}'
scan "management source"  198.51.100.10 198.51.100.1 "tcp/22"
scan "tunnel (wg-fed0)"   169.254.10.0  169.254.10.1 "tcp/7448"
scan "mesh (wt0)"         100.127.0.9   100.127.0.1  ""
if inp ping -c 1 -W 1 -I 198.51.100.10 198.51.100.1 >/dev/null 2>&1; then
  log "FAIL  ping answered after icmp-echo was dropped"; FAILS=$((FAILS + 1))
else
  log "PASS  ping unanswered after icmp-echo was dropped"
fi

log "== edge, wireguard: a loosening with a reason (published port 9000)"
load edge-wireguard '{"other-tcp": {"ports": [9000], "reason": "a published service the site runs"}}'
scan "outsider (published 9000 now admitted)" 203.0.113.9 203.0.113.1 "tcp/9000"

log "== edge, ipsec-fips: baseline"
load edge-ipsec
scan "partner endpoint"   192.0.2.20    192.0.2.1    "udp/500 udp/4500"
scan "not the partner"    192.0.2.10    192.0.2.1    ""
scan "tunnel (ipsec-xab)" 169.254.11.0  169.254.11.1 "tcp/7448"
scan "management source"  198.51.100.10 198.51.100.1 "tcp/22"

log "== core: baseline"
load core
scan "management source"  198.51.100.10 198.51.100.1 "tcp/22 tcp/7447"
scan "outsider"           203.0.113.9   203.0.113.1  "tcp/7447"
scan "mesh (wt0)"         100.127.0.9   100.127.0.1  "tcp/7447 udp/5353"

log "== core: tightening override"
load core '{"fabric-tls": {"sources": ["100.127.0.0/16"]}}'
scan "outsider"           203.0.113.9   203.0.113.1  ""
scan "mesh (wt0)"         100.127.0.9   100.127.0.1  "tcp/7447 udp/5353"
scan "management source"  198.51.100.10 198.51.100.1 "tcp/22"

# --- profile host (HOSTH-FW) ----------------------------------------------------
# A Podman (netavark) bridge: Q reaches H over a link named podman0.
$SUDO ip link add "hfwtmp$$" type veth peer name "hfwtmq$$"
$SUDO ip link set "hfwtmp$$" netns "$H"; $SUDO ip link set "hfwtmq$$" netns "$Q"
inh ip link set "hfwtmp$$" name podman0; $SUDO ip netns exec "$Q" ip link set "hfwtmq$$" name eth0
inh ip addr add 10.88.0.1/24 dev podman0; inh ip link set podman0 up
$SUDO ip netns exec "$Q" ip addr add 10.88.0.2/24 dev eth0
$SUDO ip netns exec "$Q" ip link set eth0 up

# A copy of the probe that an unprivileged uid can read ($WORK is private).
PROBE_ANY="$(mktemp -d /tmp/hfwprobe.XXXXXX)"
chmod 0755 "$PROBE_ANY"; cp "$PROBE" "$PROBE_ANY/probe.py"; chmod 0644 "$PROBE_ANY/probe.py"

# P answers what H's own processes send: tcp/443 and udp/53,123 on 192.0.2.10 and .20.
inp python3 "$PROBE" serve tcp:443 udp:53,123 > "$WORK/peer.out" 2>&1 &
PEER_SERVER_PID=$!
for _ in 1 2 3 4 5 6 7 8 9 10; do grep -q ready "$WORK/peer.out" 2>/dev/null && break; sleep 0.3; done

# host_doc <outbound mode> [ssh_rate JSON]: the host profile with a destination list
# that admits DNS and time on 192.0.2.10 and, for root only, tcp/443 on 192.0.2.20.
host_doc() {
  python3 - "$1" "${2:-}" > "$WORK/host.json" <<'PY'
import json, sys
doc = {"schema": "goat-host-firewall-input/v1", "profile": "host",
       "host": {"ssh_port": 22, "management_sources": ["198.51.100.10/32"],
                "mesh_interface": "wt0", "mesh_udp_ports": []},
       "outbound": {"mode": sys.argv[1],
                    "allow": [{"name": "dns", "destinations": ["192.0.2.10"], "proto": "udp", "ports": [53]},
                              {"name": "ntp", "destinations": ["192.0.2.10"], "proto": "udp", "ports": [123]}],
                    "root_only": [{"name": "packages", "destinations": ["192.0.2.20"], "proto": "tcp", "ports": [443]}]}}
if sys.argv[2]:
    doc["host"]["ssh_rate"] = json.loads(sys.argv[2])
    doc["override"] = {}
print(json.dumps(doc))
PY
}
load_host() {
  python3 "$RENDER" --input "$WORK/host.json" > "$WORK/r.nft"
  inh nft -f "$WORK/r.nft"
  log "loaded host profile ($(tail -n 1 "$WORK/r.nft"))"
}
# out <label> <dst> <specs> <expected> [uid]: what H's own process (root, or uid) reaches.
out() {
  local label="$1" dst="$2" specs="$3" want="$4" uid="${5:-}" got
  if [ -n "$uid" ]; then
    got="$(inh setpriv --reuid="$uid" --regid="$uid" --clear-groups python3 "$PROBE_ANY/probe.py" scan 192.0.2.1 "$dst" $specs | tr '\n' ' ' | sed 's/ $//')"
  else
    got="$(inh python3 "$PROBE" scan 192.0.2.1 "$dst" $specs | tr '\n' ' ' | sed 's/ $//')"
  fi
  if [ "$got" = "$want" ]; then log "PASS  $label: reached [$got]"
  else log "FAIL  $label: reached [$got], want [$want]"; FAILS=$((FAILS + 1)); fi
}

log "== host: baseline, outbound log"
host_doc log; load_host
scan "management source"  198.51.100.10 198.51.100.1 "tcp/22"
scan "outsider"           203.0.113.9   203.0.113.1  ""
scan "mesh (wt0)"         100.127.0.9   100.127.0.1  ""
got="$($SUDO ip netns exec "$Q" python3 "$PROBE" scan 10.88.0.2 10.88.0.1 tcp:8000 | tr '\n' ' ' | sed 's/ $//')"
[ "$got" = "tcp/8000" ] && log "PASS  podman0 bridge: open [$got]" || {
  log "FAIL  podman0 bridge: open [$got], want [tcp/8000]"; FAILS=$((FAILS + 1)); }
out "outbound log, listed and not" 192.0.2.10 "tcp:443 udp:53,123" "tcp/443 udp/53 udp/123"
out "outbound log, root-only as nobody" 192.0.2.20 "tcp:443" "tcp/443" 65534
inh nft list chain inet goat_host_firewall output | grep -q 'counter packets [1-9][0-9]* .*outbound-default' \
  && log "PASS  outbound log counted what the list does not hold" || {
  log "FAIL  outbound log counted nothing"; FAILS=$((FAILS + 1)); }

log "== host: outbound enforce"
host_doc enforce; load_host
out "outbound enforce, listed only"  192.0.2.10 "tcp:443 udp:53,123" "udp/53 udp/123"
out "outbound enforce, root-only as root"   192.0.2.20 "tcp:443" "tcp/443"
out "outbound enforce, root-only as nobody" 192.0.2.20 "tcp:443" "" 65534
scan "management source still in" 198.51.100.10 198.51.100.1 "tcp/22"

log "== host: per-source SSH limit (2 new connections, then 1 a minute)"
host_doc off '{"per_minute": 1, "burst": 2}'; load_host
for i in 1 2; do scan "management source, connection $i" 198.51.100.10 198.51.100.1 "tcp/22"; done
# The kernel's limit admits the burst plus up to one rate's worth; by the fifth new
# connection within the minute the source is over it.
cut=""
for i in 3 4 5; do
  got="$(inp python3 "$PROBE" scan 198.51.100.10 198.51.100.1 tcp:22 | tr -d '\n')"
  [ -z "$got" ] && { cut="$i"; break; }
done
[ -n "$cut" ] && log "PASS  management source over the limit: connection $cut dropped" || {
  log "FAIL  management source: five new connections in a minute all admitted"; FAILS=$((FAILS + 1)); }

if [ "$FAILS" -gt 0 ]; then log "FAIL ($FAILS)"; exit 1; fi
log "PASS"
