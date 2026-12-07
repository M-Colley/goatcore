# shellcheck shell=bash disable=SC2034 # read by ops/e2e/vm/run.sh
# scapegoat (docs/design/goatbuilder-build-targets.md, the scapegoat type): the C2 side
# of a sensor link, for a sensor that sends nothing until it is spoken to. Phase 13
# installs scapegoat from the public row of this checkout's pins (opt-in, which this
# goatnet lists), its SHA256SUMS verified against its signature on the operator's
# machine, by ops/ansible/scapegoat-deploy.yml: the goatnet's site file first, from the
# machine's host_vars scapegoat_toml, then the archive's own install.sh, which keeps it.
#
# First the machine declares no scapegoat_toml: refused before anything is installed
# (GB-604). Then the machine's wired interface, tap0, holds 198.51.100.1/24, as the
# site's network gives it, and the sensor is a far end of the link
# (ops/e2e/vm/tap-farend.py sensor, at 198.51.100.2): it answers ARP and sends nothing
# until a toy keepalive reaches it. scapegoat speaks first, the link is established,
# what the sensor sends is forwarded to a listener on the machine, and the site's
# acceptance rows pass. Phase 13 again restarts nothing and keeps the site file. With
# the service stopped, then with the sensor gone, the row that asks each must fail.
#
# On a real host (run.sh RUN_HOST, the hardware tier), which has no link to a far end,
# the sensor is scapegoat's own simulator of the toy protocol, which also waits to be
# spoken to, on the host's loopback, started once phase 13 has installed it; the session
# is on the loopback too. The host is first cleared of an earlier run's scapegoat.
VM_TAPS=1
# One far end pair on the one hub: four loopback UDP ports from a free base.
VM_TAP_FAREND="$(python3 -c '
import socket
for base in range(41000, 60000, 100):
    try:
        ss = []
        for p in range(base + 10, base + 14):
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.bind(("127.0.0.1", p)); ss.append(s)
    except OSError:
        continue
    print(base); break
')"
SENSOR=(python3 "$HERE/tap-farend.py" "$VM_TAP_FAREND" sensor)
PUBLIC="scapegoat"
OPT_IN="scapegoat"
SG_ARCHIVE="scapegoat-0.1.0.tar.gz"
SG_PORT=47000
SG_SENSOR_PORT=47001
SG_FORWARD_PORT=47100
# The platform family: run.sh --family names it; otherwise small-computer on an arm64 VM
# and host-class elsewhere, a real host included.
VM_FAMILY="${VM_FAMILY:-$([ "$VM_ARCH" = arm64 ] && [ -z "${RUN_HOST:-}" ] && echo small-computer || echo host-class)}"
SG_FAMILY="platform_family: $VM_FAMILY"
SG_LOCAL="198.51.100.1"; SG_PEER="198.51.100.2"; SG_EXPECT="expected_local_address = \"198.51.100.1/24\""
[ -z "${RUN_HOST:-}" ] || { SG_LOCAL="127.0.0.1"; SG_PEER="127.0.0.1"; SG_EXPECT="# the session is on the host's loopback"; }
# The site file: one session to the sensor on the wired link, every message it sends
# copied to a listener on the machine. Keepalives every 3 s (the archive's toy profile).
SG_TOML="scapegoat_toml: |
  profile = \"sim-local\"
  node_name = \"$NODE\"
  $SG_EXPECT
  [sessions.sensor]
  protocol = \"toy\"
  enabled = true
  local = \"$SG_LOCAL:$SG_PORT\"
  peer = \"$SG_PEER:$SG_SENSOR_PORT\"
  forward = [\"127.0.0.1:$SG_FORWARD_PORT\"]"
HOST_VARS="$SG_FAMILY
$SG_TOML"
ROWS=scapegoat-service-runs,scapegoat-sensor-links-established
ROW_VARS=(scapegoat_host="$NODE" has_scapegoat=true)
# The type requires an encrypted root, which the checkout cannot show: UNKNOWN. A
# cloud image's root is not encrypted, so doctor --live exits 1 on that row too.
DOCTOR_CHECKOUT_EXIT=1
DOCTOR_CHECKOUT_SAYS=("UNKNOWN — scapegoat requires an encrypted root")

join_13() {
  local rc=0 f
  "${JOIN[@]}" --from 13 --to 13 || rc=$?
  for f in "$(find "$HOME/.goat/state/runs" -maxdepth 1 -mindepth 1 | sort | tail -1)"/logs/*-13.log; do cat "$f"; done
  return "$rc"
}

# The machine's host_vars as given (one commit to the goatnet's checkout, as a person
# would make it).
sg_declare() {
  printf '%s\n' "$2" > "ops/ansible/host_vars/$NODE.yml"
  git -c user.name="vm harness" -c user.email=vm@localhost -c commit.gpgsign=false commit -qam "vm harness: $1" || return 1
  git push -q origin HEAD:main && echo "declared: $1"
}

# Phase 13 with no scapegoat_toml declared, then the declaration put back.
join_13_undeclared() {
  local rc=0
  sg_declare "no scapegoat_toml" "$SG_FAMILY" > /dev/null || return 1
  join_13 || rc=$?
  sg_declare "scapegoat_toml" "$HOST_VARS" > /dev/null || return 1
  return "$rc"
}

# The site's network gives the wired interface its address; nothing of goat does.
sg_link() {
  vm_ssh 'sudo ip addr replace 198.51.100.1/24 dev tap0 && sudo ip link set tap0 up && ip -br addr show tap0'
}

# The sensor, in the background for the rest of the run; sg_sensor_stop ends it and
# prints its report.
sg_sensor_start() {
  local secs=1800
  [ "$VM_ARCH" != arm64 ] || secs=14400
  "${SENSOR[@]}" --from 1a --port "$SG_SENSOR_PORT" --seconds "$secs" --report "$RECORD/far-end-sensor.json" \
    > "$RECORD/far-end-sensor.log" 2>&1 &
  echo "$!" > "$WORK/sensor.pid"
  sleep 1
  kill -0 "$(cat "$WORK/sensor.pid")" && cat "$RECORD/far-end-sensor.log"
}
sg_sensor_stop() {
  [ -s "$WORK/sensor.pid" ] || return 0
  kill "$(cat "$WORK/sensor.pid")" 2>/dev/null || true
  wait "$(cat "$WORK/sensor.pid")" 2>/dev/null || true
  : > "$WORK/sensor.pid"
  cat "$RECORD/far-end-sensor.log"
  python3 -c 'import json, sys; r = json.load(open(sys.argv[1])); print("\n".join("%s: %s" % kv for kv in r.items()))' "$RECORD/far-end-sensor.json"
}
type_cleanup() {
  if [ -n "${RUN_HOST:-}" ]; then sg_sim_stop > /dev/null 2>&1 || true; else sg_sensor_stop > /dev/null 2>&1 || true; fi
}

# On a host: scapegoat's toy simulator on the loopback, as the far end.
sg_sim_start() {
  # shellcheck disable=SC2016 # expanded on the host
  vm_ssh "nohup scapegoat sim toy --bind 127.0.0.1:$SG_SENSOR_PORT --interval 1 --data-every 1 > /tmp/scapegoat-far-end.log 2>&1 < /dev/null & echo \$! > /tmp/scapegoat-far-end.pid; sleep 2; cat /tmp/scapegoat-far-end.log"
}
sg_sim_stop() {
  # shellcheck disable=SC2016 # expanded on the host
  vm_ssh 'test -s /tmp/scapegoat-far-end.pid && kill "$(cat /tmp/scapegoat-far-end.pid)" 2>/dev/null; rm -f /tmp/scapegoat-far-end.pid; cat /tmp/scapegoat-far-end.log'
}

# On a host: an earlier run's scapegoat taken away, so the refusal finds nothing installed.
sg_host_clear() {
  vm_ssh 'sudo sh -c "systemctl disable --now scapegoat 2>/dev/null; rm -rf /opt/scapegoat /etc/scapegoat /etc/systemd/system/scapegoat.service /usr/local/bin/scapegoat /opt/goat/releases/scapegoat; systemctl daemon-reload" && echo cleared'
}

# What the play installed, read on the machine: the release it came from, the site
# file's owner and mode and whether it is the declared text, and the service.
sg_installed() {
  local want
  want="$(python3 -c 'import sys, yaml; sys.stdout.write(yaml.safe_load(open(sys.argv[1]))["scapegoat_toml"])' "ops/ansible/host_vars/$NODE.yml" | sha256sum | cut -d' ' -f1)"
  # shellcheck disable=SC2016 # expanded on the VM
  vm_ssh "set -e; cat \"\$(dirname \"\$(readlink -e /opt/goat/releases/scapegoat/current)\")/.ref\"; echo
sudo stat -c '%n %U:%G %a' /etc/scapegoat/scapegoat.toml
[ \"\$(sudo sha256sum /etc/scapegoat/scapegoat.toml | cut -d' ' -f1)\" = $want ] && echo 'the site file is the declared text'
systemctl is-active scapegoat"
}

# The link, as scapegoat itself reports it, once it has had time to come up.
sg_status() {
  # shellcheck disable=SC2016 # expanded on the VM
  vm_ssh 'for i in $(seq 1 30); do scapegoat status --json | grep -q "\"established\"" && break; sleep 2; done; scapegoat status'
}

# Every message the sensor sends is copied to the forward listener: count 10 seconds of them.
sg_forwarded() {
  vm_ssh "python3 - $SG_FORWARD_PORT" <<'PY'
import socket, sys, time
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
s.bind(("127.0.0.1", int(sys.argv[1])))
s.settimeout(0.5)
n, end = 0, time.time() + 10
while time.time() < end:
    try:
        s.recv(65535)
        n += 1
    except socket.timeout:
        pass
print("forwarded %d messages in 10 s" % n)
sys.exit(0 if n else 1)
PY
}

# When the service last started, and the site file's checksum: a second phase 13 must
# leave both as they were.
sg_since() {
  vm_ssh 'systemctl show -p ActiveEnterTimestampMonotonic --value scapegoat; sudo sha256sum /etc/scapegoat/scapegoat.toml'
}
sg_since_save() { sg_since > "$WORK/since.before" && cat "$WORK/since.before"; }
sg_since_kept() {
  sg_since > "$WORK/since.now" || return 1
  cat "$WORK/since.now"
  cmp "$WORK/since.before" "$WORK/since.now" && echo "not restarted, the site file kept"
}

# rows_with <how to break it> <how to put it back>: the rows, with one rule broken on
# the machine (each a command run there).
rows_with() {
  local rc=0
  vm_ssh "$1"
  acceptance "$ROWS" "${ROW_VARS[@]}" || rc=$?
  vm_ssh "$2" || true
  return "$rc"
}

type_cases() {
  [ -z "${RUN_HOST:-}" ] || step host-cleared 0 "cleared" -- sg_host_clear
  step phase-13-undeclared 1 "GB-604 scapegoat's site configuration is not declared" "!scapegoat is running" -- join_13_undeclared
  step nothing-installed 0 "absent" -- vm_ssh 'test ! -e /opt/scapegoat && test ! -e /etc/systemd/system/scapegoat.service && echo absent'
  if [ -z "${RUN_HOST:-}" ]; then
    step link 0 "198.51.100.1/24" -- sg_link
    step sensor 0 "silent until spoken to" -- sg_sensor_start
  fi
  step phase-13 0 "release verified:" "$SG_ARCHIVE" "scapegoat-deploy.yml" "failed=0" "!fatal:" -- join_13
  [ -z "${RUN_HOST:-}" ] || step sensor 0 "silent until spoken to" -- sg_sim_start
  step installed 0 "USAREUR-AF/scapegoat@scapegoat-v0.1.0@sha256:" "/etc/scapegoat/scapegoat.toml root:root 640" "the site file is the declared text" "active" -- sg_installed
  step established 0 "established" -- sg_status
  step forwarded 0 "forwarded" -- sg_forwarded
  step acceptance 0 "PASS  scapegoat-service-runs" "PASS  scapegoat-sensor-links-established" -- acceptance "$ROWS" "${ROW_VARS[@]}"
  step since 0 -- sg_since_save
  step phase-13-again 0 "failed=0" "!fatal:" -- join_13
  step kept 0 "not restarted, the site file kept" -- sg_since_kept
  step doctor-live 1 "scapegoat at $SITE" "!FAIL  scapegoat $NODE" -- "${DOCTOR[@]}" --live
  # The rules broken on the machine: the row that asks each must fail.
  step service-stopped-caught 1 "FAIL  scapegoat-service-runs" -- \
    rows_with "sudo systemctl stop scapegoat" "sudo systemctl start scapegoat"
  step re-established 0 "established" -- sg_status
  # The sensor was spoken to by the machine's session (it sends no toy message before
  # that, tests/test_vm_type_scapegoat.py), and it answered there.
  if [ -n "${RUN_HOST:-}" ]; then
    step sensor-stopped 0 "first keepalive from 127.0.0.1:$SG_PORT; answering there" -- sg_sim_stop
  else
    step sensor-stopped 0 "spoken_to_by: 198.51.100.1:$SG_PORT" -- sg_sensor_stop
  fi
  # Two keepalive intervals and the margin with nothing from the sensor: the link is lost.
  step sensor-gone-caught 1 "FAIL  scapegoat-sensor-links-established" "PASS  scapegoat-service-runs" -- \
    rows_with "sleep 15" true
}
