# shellcheck shell=bash disable=SC2034 # read by ops/e2e/vm/run.sh
# goatrope (design section 3.8, ops/goatbuilder/targets/goatrope.yaml): a tap that also
# runs goatrope's decode-and-send, which sends the UDP datagrams it names from the tap's
# copy of the link to a destination over the machine's own interfaces, never a tap port.
# Phase 13 puts on it what goatrope needs (network-tap-machine.yml), then installs
# goatrope from this checkout's public pin (opt-in, which this goatnet lists), its
# archive verified on the operator's machine, and its play writes the machine's
# goatrope.toml from tap, goatrope_record and goatrope_extra_toml.
#
# The machine listens on two ports, as a network tap does (network-tap.sh, whose
# helpers and far ends this file uses). Five declarations are refused before any phase
# (GB-605): no goatrope_extra_toml, one with no role beyond the tap, one with a [tap]
# table (the tap is declared once, in tap), one with a [relay], and one that is not TOML.
# Then it declares two [[send]]s on tap0. feed-a writes the UDP datagrams to port 5000 to
# a file in goatrope's send directory: three sent on the link from far end 1a reach the
# file. feed-b forwards the UDP datagrams to port 40200 to a network destination, this
# machine, which the VM reaches as 10.0.2.2 over mgmt0 (QEMU's user networking):
# udp-feed.py sends 500 numbered datagrams on the link and counts them there. The
# machine sends no frame on the link, forwarding or idle, phase 13 again changes nothing, and
# doctor --target --live holds it to its tap (the cloud image's root is not encrypted:
# that row fails, as on a network tap).
VM_FAMILY="${VM_FAMILY:-$([ "$VM_ARCH" = arm64 ] && echo small-computer || echo host-class)}"
# shellcheck source=ops/e2e/vm/types/network-tap.sh
. "$HERE/types/network-tap.sh"
COMPONENTS=""; GROUP_PINS=""
PUBLIC="goatrope"
OPT_IN="goatrope"
DOCTOR_CHECKOUT_EXIT=1
DOCTOR_CHECKOUT_SAYS=("UNKNOWN — goatrope requires an encrypted root")
ROPE_PAYLOAD=676f6174726f70652d73656e64
ROPE_FILE=/var/lib/goatrope/send/feed-a.jsonl
# feed-b's port on the link, and its destination's port on this machine: in the hundred
# ports of the base this run holds (vm.sh vm_tap_farend_base), clear of the far ends.
ROPE_NET_PORT=40200
ROPE_SINK=$((VM_TAP_FAREND + 90))
ROPE_FEED=(python3 "$HERE/udp-feed.py" "$VM_TAP_FAREND" --from 1a --port "$ROPE_NET_PORT" --sink "$ROPE_SINK")
ROPE_TAP="platform_family: $VM_FAMILY
tap:
  mode: listen
  source: bypass-relay
  ports: [tap0, tap1]
  management: mgmt0
$TAP_RECORD
  ports: [tap0, tap1]
tap_watchdog_module: i6300esb"
ROPE_SEND="$ROPE_TAP
goatrope_extra_toml: |
  [[send]]
  name = \"feed-a\"
  port = \"tap0\"
  match = { protocol = \"udp\", dst_port = 5000 }
  to = [{ url = \"file://$ROPE_FILE\", format = \"jsonl\", max_mb = 5 }]
  [[send]]
  name = \"feed-b\"
  port = \"tap0\"
  match = { protocol = \"udp\", dst_port = $ROPE_NET_PORT }
  to = [\"udp://10.0.2.2:$ROPE_SINK\"]"
HOST_VARS="$ROPE_SEND"
# Refused: the declaration above with one thing wrong in each.
ROPE_EXTRA_TAP="$ROPE_SEND
  [tap]
  mode = \"inline\""
# The table goatrope's own example has, on documentation addresses: goatbuilder refuses
# it because a relay is not part of the type.
ROPE_EXTRA_RELAY="$ROPE_SEND
  [relay]
  remote_interface = \"wt0\"
  link_interface = \"tap1\"
  link_address = \"192.0.2.50/24\"
  allow = [{ direction = \"both\", protocol = \"udp\", remote = \"203.0.113.20\", listen_port = 40000, target = \"192.0.2.10\", target_port = 40000 }]"
ROPE_BAD_TOML="$ROPE_SEND
  [[send]
  name = \"feed-c\""

# feed-a's service, and what it wrote: the file is in its StateDirectory, which
# systemd keeps under /var/lib/private while the service's user is dynamic.
rope_send_active() { vm_ssh 'systemctl is-active goatrope-send@feed-a'; }
rope_sent() {
  sleep 3
  # shellcheck disable=SC2016 # it runs on the VM
  vm_ssh "f=$ROPE_FILE; sudo test -e \"\$f\" || f=/var/lib/private/goatrope/send/feed-a.jsonl; sudo cat \"\$f\"; printf 'lines: %s\n' \"\$(sudo cat \"\$f\" | wc -l)\""
}

# The numbered feed, counted at feed-b's destination, and both tap ports' transmit counters
# before and after it: what the machine forwards leaves by mgmt0, never by a tap port.
rope_tx() { vm_ssh 'cat /sys/class/net/tap0/statistics/tx_packets /sys/class/net/tap1/statistics/tx_packets | tr "\n" " "'; }
rope_feed() {
  local a b
  a="$(rope_tx)" || return 1
  "${ROPE_FEED[@]}" --count 500 || return 1
  b="$(rope_tx)" || return 1
  echo "frames sent by tap0, tap1 while it forwarded: before $a, after $b"
  [ "$a" = "$b" ] && echo "no frame sent"
}

type_cases() {
  tap_declare "no goatrope_extra_toml" "$ROPE_TAP" > /dev/null
  step refused-no-role 1 "GB-605" "its host_vars declare no goatrope_extra_toml" "!Phase 1 ·" -- "${JOIN[@]}" --dry-run
  tap_declare "a goatrope_extra_toml with no role" "$ROPE_TAP
goatrope_extra_toml: |
  # nothing" > /dev/null
  step refused-only-records 1 "GB-605" "a machine that only records is a network-tap" "!Phase 1 ·" -- "${JOIN[@]}" --dry-run
  tap_declare "a [tap] table in goatrope_extra_toml" "$ROPE_EXTRA_TAP" > /dev/null
  step refused-tap-table 1 "GB-605" "[tap] is rendered by goatrope's play" "!Phase 1 ·" -- "${JOIN[@]}" --dry-run
  tap_declare "a relay" "$ROPE_EXTRA_RELAY" > /dev/null
  step refused-relay 1 "GB-605" "it declares [relay]" "!Phase 1 ·" -- "${JOIN[@]}" --dry-run
  tap_declare "a goatrope_extra_toml that is not TOML" "$ROPE_BAD_TOML" > /dev/null
  step refused-bad-toml 1 "GB-605" "it is not TOML" "!Phase 1 ·" -- "${JOIN[@]}" --dry-run
  step declared-send 0 "declared: send" -- tap_declare send "$ROPE_SEND"
  step plan-names-the-send 0 "decode-and-send: send feed-a on tap0 to 1 destination; send feed-b on tap0 to 1 destination" -- "${JOIN[@]}" --dry-run
  step phase-13 0 "release verified: $GOATROPE_ARCHIVE" "TASK [goatrope | install the tap]" "failed=0" "!fatal:" -- join_13
  step tap-machine-by-goatbuilder 0 "tcpdump install ok installed" "ethtool install ok installed" "loaded at boot: i6300esb" "watchdog device: /dev/watchdog0" -- tap_machine
  step goatrope-installed 0 "goatrope deploy task: changed:" -- tap_deploy_was
  step goatrope-check 0 "matches the declaration" -- tap_check
  step send-running 0 "active" -- rope_send_active
  step feed-to-the-send 0 "sent 3 UDP datagrams to 198.51.100.2:5000 from end 1a" -- "${FAREND_UDP[@]}" --from 1a --port 5000 --payload "$ROPE_PAYLOAD"
  step sent-to-the-file 0 "\"payload_hex\": \"$ROPE_PAYLOAD\"" "\"dport\": 5000" "lines: 3" -- rope_sent
  step sent-to-the-network 0 "received 500 of them at the send's destination" "no frame sent" -- rope_feed
  step listen-sends-nothing 0 "no frame sent" -- tap_silent
  step phase-13-again 0 "failed=0" "!fatal:" -- join_13
  step goatrope-left-alone 0 "goatrope deploy task: ok:" -- tap_deploy_was
  step doctor-live 1 "goatrope at $SITE" "tap0, tap1 in no bridge, and every frame they would send is dropped" \
    "no address on tap0, tap1" "a recorder is on the port, not on a bridge" "the root is not encrypted" \
    "!FAIL  tap $NODE listen" "!FAIL  tap $NODE addresses" "!FAIL  tap $NODE recording" "!FAIL  tap $NODE silent" -- "${DOCTOR[@]}" --live
}
