# shellcheck shell=bash disable=SC2034 # read by ops/e2e/vm/run.sh
# network-tap (design section 3.8): a tap with two wired interfaces. Phase 13 installs
# goatrope, the tap's own software, from its published release: the archive verified on
# the operator's machine against this pin (its checksums file's keyless signature, by
# goatrope's release workflow), and its play run from that archive (`release.play`).
# The machine is joined inline, then declared listening and deployed again.
#
# The refusals: no mode, and management on a tap port, before any phase (GB-380); a
# root that is not encrypted, by `doctor --target --live` (a cloud image's is not).
#
# The link: each tap interface is a QEMU hub that also holds two far ends, a and b, on
# this machine (vm.sh VM_TAP_FAREND, ops/e2e/vm/tap-farend.py). A numbered feed sent
# from one end is counted where it arrives, and in the machine's own recording
# (ops/e2e/vm/tap-count.py). Inline, the feed crosses the machine both ways and every
# frame is recorded on tap0, the one bridge port recorded. Listening, the hub stands in
# for the passive tap the declaration names: each port's feed is recorded on that port
# only, nothing reaches the other port, and once the tap stops (its recorders stopped
# and both ports down on the machine) the far end still gets every frame. The machine
# is not powered off for that: QEMU forwards no frame while its guest is stopped, so
# the hubs would stop with it.
#
# first-bite on the tap (design sections 3.2 and 3.8: what reads the recording is a
# service the machine may run, not part of the type): while it listens, `goatbuilder
# deploy` installs first-bite's published release on the tap's group, capturing on tap0.
# A heartbeat of the release's weather-station dictionary, sent from far end 1a as two
# hosts on the link would send it, is decoded, and the tap still sends nothing and
# still holds to its declaration. deploy verifies the goatnet's signed intent first, so
# the synthetic goatnet's intent is signed by a key made for this run alone.
VM_TAPS=2
# Two far ends on each of the two hubs: eight loopback UDP ports from a free base.
VM_TAP_FAREND="$(python3 -c '
import socket
for base in range(41000, 60000, 100):
    try:
        ss = []
        for p in [base + 10 * h + e for h in (1, 2) for e in range(4)]:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.bind(("127.0.0.1", p)); ss.append(s)
    except OSError:
        continue
    print(base); break
')"
FAREND=(python3 "$HERE/tap-farend.py" "$VM_TAP_FAREND" feed)
FAREND_UDP=(python3 "$HERE/tap-farend.py" "$VM_TAP_FAREND" udp)
STEADY=(python3 "$HERE/tap-farend.py" "$VM_TAP_FAREND" steady)
GOATROPE_PIN="USAREUR-AF/goatrope@goatrope-v0.4.2@sha256:da552c1da54edf58970dd15453bc2fe50884090a1a7bc69b6ac9fb4f4ec2c764"
GOATROPE_ARCHIVE="goatrope-0.4.2.tar.gz"
FB_PIN="USAREUR-AF/first-bite@v1.1.0@sha256:b8776f12584ae4bf283ca647b87c86d21b5e0835ff3ae153c4d8e7d89f4bc499"
FB_amd64="first-bite-1.1.0-x86_64-linux-gnu.tar.gz"
FB_arm64="first-bite-1.1.0-aarch64-linux-gnu.tar.gz"
FB_FILE="$(eval echo "\$FB_$VM_ARCH")"
COMPONENTS="  goatrope:
    var: goatrope_release
    artifact_type: release
    owns_state: true
    rollback: pin-revert
    fleet: \"$GOATROPE_PIN\"
    release:
      checksums: SHA256SUMS
      files: {amd64: $GOATROPE_ARCHIVE, arm64: $GOATROPE_ARCHIVE}
      signer: https://github.com/USAREUR-AF/goatrope/.github/workflows/release.yml
      play: deploy/ansible/goatrope-deploy.yml
  first-bite:
    var: first_bite_release
    artifact_type: release
    owns_state: true
    rollback: pin-revert
    fleet: \"$FB_PIN\"
    release:
      checksums: SHA256SUMS
      bundle: attestation
      files: {amd64: $FB_amd64, arm64: $FB_arm64}
      signer: https://github.com/USAREUR-AF/first-bite/.github/workflows/release.yml"
GROUP_PINS="goatrope_release: \"$GOATROPE_PIN\"
first_bite_release: \"$FB_PIN\""
# The type requires an encrypted root, which the checkout cannot show: UNKNOWN.
DOCTOR_CHECKOUT_EXIT=1
DOCTOR_CHECKOUT_SAYS=("UNKNOWN — network-tap requires an encrypted root")
TAP_RECORD="goatrope_record:
  filter: \"\"
  file_mb: 5
  files: 4"
# The platform family: small-computer unless run.sh --family names another.
VM_FAMILY="${VM_FAMILY:-small-computer}"
TAP_INLINE="platform_family: $VM_FAMILY
tap:
  mode: inline
  ports: [tap0, tap1]
  management: mgmt0
$TAP_RECORD
  ports: [tap0]
tap_watchdog_module: i6300esb"
TAP_LISTEN="platform_family: $VM_FAMILY
tap:
  mode: listen
  source: bypass-relay
  ports: [tap0, tap1]
  management: mgmt0
$TAP_RECORD
  ports: [tap0, tap1]
tap_watchdog_module: i6300esb
first_bite_interface: tap0
first_bite_dictionary: weather-station"
HOST_VARS="$TAP_INLINE"

# The machine's declaration, changed in the goatnet's repository as a person would.
tap_declare() {
  printf '%s\n' "$2" > "$CLONE/ops/ansible/host_vars/$NODE.yml"
  git -C "$CLONE" -c user.name="vm harness" -c user.email=vm@localhost -c commit.gpgsign=false commit -q -am "vm harness: $1"
  git -C "$CLONE" push -q origin HEAD:main
  echo "declared: $1"
}

# goatrope installs no package: the machine needs tcpdump and ethtool, and a watchdog
# device, as goatrope's own deploy guide says. join-node phase 13 puts them there
# (network-tap-machine.yml); the VM's watchdog is QEMU's i6300esb, declared in host_vars.
tap_machine() {
  vm_ssh 'sh -eu' <<'VM'
dpkg-query -W -f '${Package} ${Status}\n' tcpdump ethtool
printf 'loaded at boot: %s\n' "$(systemctl is-enabled --quiet goat-tap-watchdog.service && sed -n 's/^ExecStart=.*modprobe -- //p' /etc/systemd/system/goat-tap-watchdog.service)"
test -c /dev/watchdog0 && echo "watchdog device: /dev/watchdog0"
VM
}

# Phase 13, and the play's own output, which goatbuilder keeps in the run's logs.
join_13() {
  local rc=0 f
  "${JOIN[@]}" --from 13 --to 13 || rc=$?
  for f in "$(find "$HOME/.goat/state/runs" -maxdepth 1 -mindepth 1 | sort | tail -1)"/logs/*-13.log; do cat "$f"; done
  return "$rc"
}

# What Ansible said of the task that runs `goatrope deploy` (the play prints no output
# of it): changed, or ok when the machine already matched. awk reads the log itself: a
# `cat | awk` pipe fails under pipefail when awk exits before cat has written the rest.
tap_deploy_was() {
  local f
  f="$(find "$HOME/.goat/state/runs" -maxdepth 1 -mindepth 1 | sort | tail -1)"
  awk 'p && NF {print "goatrope deploy task: " $1; exit} /^TASK \[goatrope-tap : goatrope-tap \| goatrope deploy\]/ {p=1}' "$f"/logs/*-13.log
}

# goatrope's own comparison of the machine with its declaration.
# shellcheck disable=SC2016 # it runs on the VM
tap_check() { vm_ssh 'sudo goatrope check; rc=$?; sudo goatrope status; exit $rc'; }

# tap_recorded <feed step> <port...>: how many frames of that step's feed the machine
# recorded on each port, once each recorder has written out what it holds (tcpdump
# writes its buffer on SIGUSR2). The signal goes to tcpdump alone: `goatrope record`,
# the recorder's other process, sets no action for it, so it would end, and systemd
# starts it again only 3 s later.
tap_recorded() {
  local run
  run="$(sed -n 's/^run \([0-9a-f]\{16\}\):.*/\1/p' "$RECORD/$1.log")"; shift
  [ -n "$run" ] || { echo "no run id in that step's log"; return 1; }
  vm_ssh "sudo pkill -USR2 -x tcpdump && sleep 2 && sudo python3 - $run $*" < "$HERE/tap-count.py"
}

# tap_power_cycle <inline|listen> <from end> <to end> <port>: gate row J22 at this tier. A
# steady feed runs across the link while the machine's power is cut 30 seconds in: an
# immediate reset from inside, with nothing written out first, as a pulled plug. QEMU
# keeps running, so the link's hub keeps passing frames between its far ends, as the
# fail-open tap device does while the machine is off. The machine comes back with no one
# touching it; its recording of the feed on the port is counted, and the far end's count
# and the recording are judged by ops/e2e/bench/tap-feed.py, as a bench run is: inline,
# every frame the far end received is recorded, the far end had an outage, and both hold
# the feed's last seconds; listen, the far end lost none and the recording has the gap.
tap_power_cycle() {
  local mode="$1" from="$2" to="$3" port="$4" d="$RECORD/power-cycle-$1" secs=180 feed cut i run ranges
  # An emulated machine boots in minutes, not seconds: the feed outlasts its boot.
  [ "$VM_ARCH" != arm64 ] || secs=1500
  mkdir -p "$d"
  "${STEADY[@]}" --from "$from" --to "$to" --rate 50 --seconds "$secs" \
    --sent "$d/sent.json" --received "$d/received.json" > "$d/feed.log" 2>&1 &
  feed=$!
  sleep 30
  # shellcheck disable=SC2016 # it runs on the VM
  vm_ssh 'sudo sh -c "echo 1 > /proc/sys/kernel/sysrq; echo b > /proc/sysrq-trigger"' > /dev/null 2>&1 &
  cut=$!
  echo "power cut at $(date -u +%T), 30 s into a $secs s feed"
  sleep 5
  kill "$cut" 2>/dev/null || true
  wait "$cut" 2>/dev/null || true
  wait "$feed" || { cat "$d/feed.log"; return 1; }
  cat "$d/feed.log"
  for i in $(seq 1 $((VM_BOOT_WAIT / 5))); do
    vm_ssh true 2>/dev/null && break
    sleep 5
  done
  # shellcheck disable=SC2016 # it runs on the VM
  vm_ssh 'echo "up since $(uptime -s)"' || { echo "the machine did not come back"; return 1; }
  run="$(sed -n 's/^run \([0-9a-f]\{16\}\):.*/\1/p' "$d/feed.log")"
  [ -n "$run" ] || { echo "no run id in the feed's log"; return 1; }
  vm_ssh "sudo pkill -USR2 -x tcpdump && sleep 2 && sudo python3 - $run $port" \
    < "$HERE/tap-count.py" > "$d/recorded.txt" 2>&1 || { cat "$d/recorded.txt"; return 1; }
  cat "$d/recorded.txt"
  ranges="$(sed -n 's/^port [^ ]* seqs: //p' "$d/recorded.txt" | grep -v '^none$' | paste -sd, - || true)"
  python3 "$HERE/../bench/tap-feed.py" judge --mode "$mode" --sent "$d/sent.json" --received "$d/received.json" \
    --recorded "${ranges:-none}" --min-outage 5 --tail 2
}

# The tap stops: every goatrope recorder stopped and both ports down, so the machine
# takes no part in the link; what it reports is read back.
tap_stop() {
  # shellcheck disable=SC2016 # it runs on the VM
  vm_ssh 'sudo systemctl stop "goatrope-record@*" && sudo ip link set tap0 down && sudo ip link set tap1 down
for p in tap0 tap1; do printf "%s %s\n" "$p" "$(cat /sys/class/net/$p/operstate)"; done
systemctl is-active "goatrope-record@*" >/dev/null 2>&1 && echo "a recorder still runs" || echo "the tap is stopped"'
}

# A listening tap sends nothing: no frame leaves either port in 30 seconds.
tap_silent() {
  # shellcheck disable=SC2016 # it runs on the VM
  vm_ssh 'set -e
a=$(cat /sys/class/net/tap0/statistics/tx_packets /sys/class/net/tap1/statistics/tx_packets | tr "\n" " ")
sleep 30
b=$(cat /sys/class/net/tap0/statistics/tx_packets /sys/class/net/tap1/statistics/tx_packets | tr "\n" " ")
echo "frames sent by tap0, tap1: before $a, after $b"
[ "$a" = "$b" ] && echo "no frame sent"'
}

# The synthetic goatnet's intent, signed by a key made for this run alone and
# committed with the pins it renders, as a goatnet's CA signs it: deploy refuses a
# goatnet whose signed intent does not verify (GB-383).
tap_sign_intent() {
  local ca=example-vm-ca g
  # run.sh's placeholder row (svc, fleet null) has no pin to render, so pins would
  # refuse it (GB-365); this goatnet does without it.
  python3 - "$CLONE/ops/pins/fleet-pins.yaml" <<'PY' || return 1
import sys
p = sys.argv[1]; t = open(p).read()
t = t.replace("  svc:\n    var: svc_image\n    fleet: null\n", "", 1)
if "ca_id_var" not in t:
    t = t.replace("    members: [", "    ca_id_var: example_ca_id\n    members: [", 1)
open(p, "w").write(t)
PY
  for g in "${ENV}_hosts" "$GROUP"; do
    mkdir -p "$CLONE/ops/ansible/group_vars/$g"
    printf 'example_ca_id: "%s"\n' "$ca" > "$CLONE/ops/ansible/group_vars/$g/ca.yml"
  done
  (cd "$CLONE" && HOME="$WORK/pins-home" "$GB" pins -C "$CLONE") || return 1
  mkdir -p "$CLONE/ops/enrollment/public-keys"
  (
    umask 077
    k="$(mktemp "$WORK/intent-key.XXXXXX")"
    trap 'rm -f "$k" "$k.sig"' EXIT
    openssl ecparam -name prime256v1 -genkey -noout -out "$k" 2>/dev/null
    openssl ec -in "$k" -pubout -out "$CLONE/ops/enrollment/public-keys/$ca.pem" 2>/dev/null
    for d in "$CLONE"/ops/consistency/intent/*/; do
      [ -f "$d/intent.json" ] || continue
      openssl dgst -sha256 -sign "$k" -out "$k.sig" "$d/intent.json"
      { base64 -w0 < "$k.sig"; printf '\n'; } > "$d/intent.json.sig"
    done
  ) || return 1
  git -C "$CLONE" add -A
  git -C "$CLONE" -c user.name="vm harness" -c user.email=vm@localhost -c commit.gpgsign=false commit -q -m "vm harness: the goatnet's intent, signed"
  git -C "$CLONE" push -q origin HEAD:main
  (cd "$CLONE" && "$GB" pins -C "$CLONE" --check) && echo "intent signed"
}

# first-bite's installed release and its service, on the tap.
fb_on_tap() {
  # shellcheck disable=SC2016 # expanded on the VM
  vm_ssh 'set -e; cat "$(dirname "$(readlink -e /opt/goat/releases/first-bite/current)")/.ref"; echo; systemctl is-active first-bite'
}

# The weather-station dictionary's heartbeat vector, sent on the link from far end 1a
# (not by the machine, which sends nothing), and what first-bite decoded of it.
tap_feed_first_bite() {
  "${FAREND_UDP[@]}" --from 1a --port 40100 --payload 01000c4b5837000001518060 || return 1
  sleep 3
  vm_ssh 'sudo tail -n 50 /var/log/first-bite/mind.log'
}

type_cases() {
  tap_declare "no tap declared" "platform_family: $VM_FAMILY
$TAP_RECORD
  ports: [tap0]" > /dev/null
  step refused-no-mode 2 "GB-380" "declare no tap" "!Phase 1 ·" -- "${JOIN[@]}" --dry-run
  tap_declare "management on a tap port" "platform_family: $VM_FAMILY
tap:
  mode: inline
  ports: [tap0, tap1]
  management: tap0
$TAP_RECORD
  ports: [tap0]" > /dev/null
  step refused-management-on-a-port 2 "GB-380" "tap0" "!Phase 1 ·" -- "${JOIN[@]}" --dry-run
  step declared-inline 0 "declared: inline" -- tap_declare inline "$TAP_INLINE"
  step phase-13-inline 0 "network tap | tcpdump and ethtool, which goatrope runs and does not install]" "release verified: $GOATROPE_ARCHIVE" "TASK [goatrope | install the tap]" "failed=0" "!fatal:" -- join_13
  step tap-machine-by-goatbuilder 0 "tcpdump install ok installed" "ethtool install ok installed" "loaded at boot: i6300esb" "watchdog device: /dev/watchdog0" -- tap_machine
  step goatrope-installed 0 "goatrope deploy task: changed:" -- tap_deploy_was
  step goatrope-check-inline 0 "matches the declaration" -- tap_check
  # A known feed across the link, each way, and in the recording on tap0, which sees both.
  step feed-inline-1-to-2 0 "received 500 of them at end 2a" -- "${FAREND[@]}" --from 1a --to 2a
  step feed-inline-2-to-1 0 "received 500 of them at end 1a" -- "${FAREND[@]}" --from 2a --to 1a
  step recorded-inline-1-to-2 0 "port tap0: 500 frames" -- tap_recorded feed-inline-1-to-2 tap0
  step recorded-inline-2-to-1 0 "port tap0: 500 frames" -- tap_recorded feed-inline-2-to-1 tap0
  # The machine's power is cut mid-feed; the checks after it read the machine it came back as.
  step power-cycle-inline 0 "PASS" -- tap_power_cycle inline 1a 2a tap0
  # A cloud image's root is not encrypted: that row fails on a machine that is otherwise a tap.
  step doctor-live-inline 1 "one bridge of exactly tap0, tap1, STP off, forward delay zero, LLDP forwarded" \
    "no address on tap0, tap1" "the default route is on mgmt0" "a recorder is on the port, not on a bridge" \
    "boot waits for none of tap0, tap1" "a hardware watchdog restarts a hung machine" "the root is not encrypted" \
    "!FAIL  tap $NODE inline" "!FAIL  tap $NODE addresses" "!FAIL  tap $NODE recording" "!FAIL  tap $NODE silent" "!FAIL  tap $NODE watchdog" -- "${DOCTOR[@]}" --live
  step phase-13-inline-again 0 "failed=0" "!fatal:" -- join_13
  step goatrope-left-alone 0 "goatrope deploy task: ok:" -- tap_deploy_was
  step declared-listen 0 "declared: listen" -- tap_declare listen "$TAP_LISTEN"
  step phase-13-listen 0 "failed=0" "!fatal:" -- join_13
  step goatrope-reinstalled 0 "goatrope deploy task: changed:" -- tap_deploy_was
  step goatrope-check-listen 0 "matches the declaration" -- tap_check
  step doctor-live-listen 1 "tap0, tap1 in no bridge, and every frame they would send is dropped" \
    "no address on tap0, tap1" "a recorder is on the port, not on a bridge" "the root is not encrypted" \
    "!FAIL  tap $NODE listen" "!FAIL  tap $NODE addresses" "!FAIL  tap $NODE recording" "!FAIL  tap $NODE silent" -- "${DOCTOR[@]}" --live
  step listen-sends-nothing 0 "no frame sent" -- tap_silent
  # Each port's feed reaches its far end, is recorded on that port only, and nothing of
  # it reaches the other port.
  step feed-listen-1 0 "received 500 of them at end 1b" -- "${FAREND[@]}" --from 1a --to 1b
  step feed-listen-2 0 "received 500 of them at end 2b" -- "${FAREND[@]}" --from 2a --to 2b
  step feed-listen-not-across 0 "received 0 of them at end 2a" -- "${FAREND[@]}" --from 1a --to 2a --expect 0
  step recorded-listen-1 0 "port tap0: 500 frames" "port tap1: 0 frames" -- tap_recorded feed-listen-1 tap0 tap1
  step recorded-listen-2 0 "port tap1: 500 frames" "port tap0: 0 frames" -- tap_recorded feed-listen-2 tap0 tap1
  step power-cycle-listen 0 "PASS" -- tap_power_cycle listen 1a 1b tap0
  # first-bite on the listening tap decodes what the link carries, and the tap is as it was.
  step intent-signed 0 "intent signed" -- tap_sign_intent
  step first-bite-deployed 0 "$FB_FILE" "!fatal:" "!REFUSE" -- "$GB" --yes deploy --env "$ENV" --component first-bite --group "$GROUP" --node "$NODE"
  step first-bite-on-the-tap 0 "$FB_PIN" "active" -- fb_on_tap
  step first-bite-decodes-the-link 0 "sent 3 UDP datagrams to 198.51.100.2:40100 from end 1a" '"message_type":"Heartbeat"' -- tap_feed_first_bite
  step listen-with-first-bite-sends-nothing 0 "no frame sent" -- tap_silent
  step goatrope-check-with-first-bite 0 "matches the declaration" -- tap_check
  step doctor-live-listen-with-first-bite 1 "tap0, tap1 in no bridge, and every frame they would send is dropped" \
    "no address on tap0, tap1" "a recorder is on the port, not on a bridge" "the root is not encrypted" \
    "!FAIL  tap $NODE listen" "!FAIL  tap $NODE addresses" "!FAIL  tap $NODE recording" "!FAIL  tap $NODE silent" -- "${DOCTOR[@]}" --live
  # The tap stops: the far end loses none.
  step listen-tap-stopped 0 "the tap is stopped" "tap0 down" "tap1 down" "!a recorder still runs" -- tap_stop
  step feed-listen-tap-stopped 0 "received 500 of them at end 1b" -- "${FAREND[@]}" --from 1a --to 1b
}
