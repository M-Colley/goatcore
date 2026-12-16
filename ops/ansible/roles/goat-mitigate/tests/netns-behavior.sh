#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
#
# netns-behavior.sh — the firewall-close switch of ADR 1340 (goat-mitigate-nft), run in
# throwaway network namespaces. A host H serves TCP and UDP ports and DNATs a published
# port to a container C on docker0, as Docker does; an outside peer P scans H.
#
# Throwing a component's switch closes its ports to P, the published port included;
# loopback still reaches them and the container on docker0 does not; a second throw changes nothing;
# a second component's rules are separate; lifting one component reopens only its ports,
# and lifting the last removes the table. Bad input is refused before nft is touched.
#
# Needs root (sudo -n), nft, ip and python3. Never touches the host's own firewall:
# everything happens in namespaces named zdm<pid>*, deleted on exit.
# usage: netns-behavior.sh
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
NFTSW="$HERE/../files/goat-mitigate-nft.sh"
PROBE="$HERE/../../goat-host-firewall/tests/probe.py"
H="zdm$$h"; P="zdm$$p"; C="zdm$$c"
WORK="$(mktemp -d)"
SERVER_PID=""
FAILS=0

log() { printf '[goat-mitigate/netns] %s\n' "$*"; }

SUDO="sudo -n"
[ "$(id -u)" = 0 ] && SUDO=""
if ! $SUDO true 2>/dev/null; then log "SKIP (needs root or passwordless sudo)"; exit 0; fi
for t in nft ip python3; do
  command -v "$t" >/dev/null 2>&1 || { log "SKIP ($t not on PATH)"; exit 0; }
done

cleanup() {
  if [ -n "$SERVER_PID" ]; then $SUDO kill "$SERVER_PID" 2>/dev/null || true; fi
  for n in "$H" "$P" "$C"; do $SUDO ip netns del "$n" 2>/dev/null || true; done
  rm -rf "$WORK"
}
trap cleanup EXIT

inh() { $SUDO ip netns exec "$H" "$@"; }
inp() { $SUDO ip netns exec "$P" "$@"; }
inc() { $SUDO ip netns exec "$C" "$@"; }

for n in "$H" "$P" "$C"; do $SUDO ip netns add "$n"; $SUDO ip netns exec "$n" ip link set lo up; done

# H eth0 <-> P out0
$SUDO ip link add "zdmtmp$$" type veth peer name "zdmtmq$$"
$SUDO ip link set "zdmtmp$$" netns "$H"; $SUDO ip link set "zdmtmq$$" netns "$P"
inh ip link set "zdmtmp$$" name eth0; inp ip link set "zdmtmq$$" name out0
inh ip addr add 198.51.100.1/24 dev eth0; inp ip addr add 198.51.100.10/24 dev out0
inh ip link set eth0 up; inp ip link set out0 up

# H docker0 <-> C eth0: C holds 10.99.0.2:80, H DNATs tcp 9000 to it.
$SUDO ip link add "zdmtmp$$" type veth peer name "zdmtmq$$"
$SUDO ip link set "zdmtmp$$" netns "$H"; $SUDO ip link set "zdmtmq$$" netns "$C"
inh ip link set "zdmtmp$$" name docker0; inc ip link set "zdmtmq$$" name eth0
inh ip addr add 10.99.0.1/24 dev docker0; inh ip link set docker0 up
inc ip addr add 10.99.0.2/24 dev eth0; inc ip link set eth0 up
inc ip route add default via 10.99.0.1
inh sysctl -qw net.ipv4.ip_forward=1
inh nft -f - <<'NFT'
table ip zdm_docker_like {
  chain prerouting {
    type nat hook prerouting priority dstnat; policy accept;
    tcp dport 9000 dnat to 10.99.0.2:80
  }
}
NFT
inc python3 "$PROBE" serve tcp:80 >/dev/null 2>&1 &

TCP="tcp:7447,8000,9000"
UDP="udp:5353"
inh python3 "$PROBE" serve tcp:7447,8000 "$UDP" > "$WORK/serve.out" 2>&1 &
SERVER_PID=$!
for _ in 1 2 3 4 5 6 7 8 9 10; do grep -q ready "$WORK/serve.out" 2>/dev/null && break; sleep 0.3; done

# check <label> <netns runner> <src> <dst> <expected open ports, space separated> [tcp ports]
# Loopback and the container scan without 9000: Docker's DNAT of a published port applies
# to traffic arriving from outside, not to the host's own or a container's own hairpin.
check() {
  local label="$1" run="$2" src="$3" dst="$4" want="$5" tcp="${6:-$TCP}" got
  got="$($run python3 "$PROBE" scan "$src" "$dst" "$tcp" "$UDP" | tr '\n' ' ' | sed 's/ $//')"
  if [ "$got" = "$want" ]; then
    log "PASS  $label: open [$got]"
  else
    log "FAIL  $label: open [$got], want [$want]"
    FAILS=$((FAILS + 1))
  fi
}

# sw <expected stdout last line> <args...>: run the switch in H
sw() {
  local want="$1" got; shift
  got="$(inh bash "$NFTSW" "$@" | tail -n 1)"
  if [ "$got" = "$want" ]; then
    log "PASS  goat-mitigate-nft $*: $got"
  else
    log "FAIL  goat-mitigate-nft $*: printed [$got], want [$want]"
    FAILS=$((FAILS + 1))
  fi
}

# refused <args...>: the switch exits 2 and leaves nft as it was
refused() {
  local before after rc=0
  before="$(inh nft list ruleset)"
  inh bash "$NFTSW" "$@" >/dev/null 2>&1 || rc=$?
  after="$(inh nft list ruleset)"
  if [ "$rc" = 2 ] && [ "$before" = "$after" ]; then
    log "PASS  refused: $*"
  else
    log "FAIL  goat-mitigate-nft $*: exit $rc (want 2), ruleset changed: $([ "$before" = "$after" ] && echo no || echo yes)"
    FAILS=$((FAILS + 1))
  fi
}

table_present() { inh nft list tables | grep -qx 'table inet goat_mitigate'; }

log "== before any switch"
check "outside peer"        inp 198.51.100.10 198.51.100.1 "tcp/7447 tcp/8000 tcp/9000 udp/5353"

log "== throw zenoh-router: 7447/tcp and the published 9000/tcp"
sw changed throw zenoh-router 7447/tcp 9000/tcp
check "outside peer"        inp 198.51.100.10 198.51.100.1 "tcp/8000 udp/5353"
check "loopback"            inh 127.0.0.1     127.0.0.1    "tcp/7447 tcp/8000 udp/5353" tcp:7447,8000
check "container on docker0" inc 10.99.0.2    10.99.0.1    "tcp/8000 udp/5353" tcp:7447,8000
sw unchanged throw zenoh-router 7447/tcp 9000/tcp
n="$(inh nft list chain inet goat_mitigate prerouting | grep -c 'goat_mitigate:zenoh-router')"
if [ "$n" = 2 ]; then log "PASS  a second throw adds no rule (2)"
else log "FAIL  zenoh-router has $n rules, want 2"; FAILS=$((FAILS + 1)); fi

log "== throw a second component: 5353/udp"
sw changed throw zenoh-mdns 5353/udp
check "outside peer"        inp 198.51.100.10 198.51.100.1 "tcp/8000"
sw "zenoh-mdns 5353/udp" list zenoh-mdns

log "== lift zenoh-router: its ports reopen, the other component's stay closed"
sw changed lift zenoh-router
check "outside peer"        inp 198.51.100.10 198.51.100.1 "tcp/7447 tcp/8000 tcp/9000"
if table_present; then log "PASS  table kept while a component has rules"
else log "FAIL  table gone too early"; FAILS=$((FAILS + 1)); fi

log "== lift the last component: the table goes"
sw changed lift zenoh-mdns
check "outside peer"        inp 198.51.100.10 198.51.100.1 "tcp/7447 tcp/8000 tcp/9000 udp/5353"
if table_present; then log "FAIL  table left after the last lift"; FAILS=$((FAILS + 1))
else log "PASS  table removed"; fi
sw unchanged lift zenoh-mdns

log "== bad input is refused, nft untouched"
refused throw zenoh-router 70000/tcp
refused throw zenoh-router 7447/sctp
refused throw zenoh-router 7447
refused throw 'Zenoh Router' 7447/tcp
refused throw zenoh-router
refused lift
refused open zenoh-router 7447/tcp

if [ "$FAILS" -gt 0 ]; then log "FAIL ($FAILS)"; exit 1; fi
log "PASS"
