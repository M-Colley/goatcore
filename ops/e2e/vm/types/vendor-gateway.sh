# shellcheck shell=bash disable=SC2034 # read by ops/e2e/vm/run.sh
# vendor-gateway (design sections 3.2 and 4.4; ADR 1255): a machine for the vendor
# bridges. Phase 13 installs the picogrid-ecn bridge from the public row of this
# checkout's pins (vendor-bridge-picogrid-ecn, opt-in, which this goatnet lists), its
# SHA256SUMS verified against its Sigstore bundle on the operator's machine, by
# ops/ansible/vendor-bridge-deploy.yml: the archive's own install.sh, then the goatnet's
# configuration. The fabric router is eclipse/zenoh in a container on this machine,
# which the VM reaches at QEMU's host address.
#
# First the goatnet supplies no configuration for the bridge: refused before anything
# is installed (GB-469). Then the bridge is installed and configured, a weather-station
# position record published on the fabric reaches the gateway's CoT destination (a UDP
# listener on the machine), and phase 13 run again leaves the running bridge as it is.
# The picogrid-ecn destination itself needs the vendor's service and its credentials,
# which no public run has, so the configuration names only an open-standard destination.
# The platform family: run.sh --family names it; else host-class on amd64 and
# small-computer on arm64.
VM_FAMILY="${VM_FAMILY:-$([ "$VM_ARCH" = arm64 ] && echo small-computer || echo host-class)}"
HOST_VARS="platform_family: $VM_FAMILY"
PUBLIC="vendor-bridge-picogrid-ecn"
OPT_IN="vendor-bridge-picogrid-ecn"
# The release the pins name (ops/pins/fleet-pins.yaml, vendor-bridge-picogrid-ecn).
VG_VER=0.1.1
VG_FILE="vendor-bridges-picogrid-ecn_${VG_VER}_linux_$VM_ARCH.tar.gz"
VG_ZENOH_IMAGE="eclipse/zenoh@sha256:157965d71e0bfd0a044d76a985ff0e5c306ad3968929168fb9678cd2a7fec23f"
VG_ZENOH_PORT="$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])')"
VG_ZENOH="goat-vm-zenoh-$$"
VG_COT_PORT=6969
# doctor --target vendor-gateway --live reads the machine (each bridge's version, release,
# configuration and service). On the small-computer family, the machine's board and
# root rows then say the VM is not a board the builder made, so doctor exits 1 there
# while the vendor-bridges row passes.
VG_LIVE_EXIT=0; [ "$VM_FAMILY" != small-computer ] || VG_LIVE_EXIT=1
GROUP_VARS="vendor_bridges:
  picogrid-ecn:
    gateway:
      mappings: [/opt/vendor-bridges/picogrid-ecn/current/share/mappings]
      destinations:
        - {name: cot-local, adapter: cot, transport: udp, address: \"127.0.0.1:$VG_COT_PORT\"}
    fabric: '{ mode: \"client\", connect: { endpoints: [\"tcp/10.0.2.2:$VG_ZENOH_PORT\"] } }'
    keys: [zagros/tracks/wx/**]"

join_13() {
  local rc=0 f
  "${JOIN[@]}" --from 13 --to 13 || rc=$?
  for f in "$(find "$HOME/.goat/state/runs" -maxdepth 1 -mindepth 1 | sort | tail -1)"/logs/*-13.log; do cat "$f"; done
  return "$rc"
}

# Phase 13 with the group's vendor_bridges taken out (one commit), then put back
# (another): the play's refusal, on the real machine.
join_13_unconfigured() {
  local gv="ops/ansible/group_vars/$GROUP/vars.yml" rc=0
  cp "$gv" "$WORK/gv.keep"
  python3 -c 'import sys, yaml; d = yaml.safe_load(open(sys.argv[1])); d.pop("vendor_bridges"); open(sys.argv[1], "w").write(yaml.safe_dump(d) if d else "{}\n")' "$gv"
  git -c user.name="vm harness" -c user.email=vm@localhost -c commit.gpgsign=false commit -qam "vm harness: no vendor_bridges for one run"
  git push -q origin HEAD:main
  join_13 || rc=$?
  cp "$WORK/gv.keep" "$gv"
  git -c user.name="vm harness" -c user.email=vm@localhost -c commit.gpgsign=false commit -qam "vm harness: vendor_bridges put back"
  git push -q origin HEAD:main
  return "$rc"
}

vg_router() { docker run -d --name "$VG_ZENOH" -p "127.0.0.1:$VG_ZENOH_PORT:7447" "$VG_ZENOH_IMAGE"; }
vg_router_gone() { docker rm -fv "$VG_ZENOH"; }

# What the play installed, read on the machine: the version current names, the pin the
# archive came from, the configuration's owner and mode, and the service.
vg_installed() {
  # shellcheck disable=SC2016 # expanded on the VM
  vm_ssh 'set -e; readlink -f /opt/vendor-bridges/picogrid-ecn/current; cat "$(dirname "$(readlink -e /opt/goat/releases/vendor-bridge-picogrid-ecn/current)")/.ref"; echo; sudo stat -c "%n %U:%G %a" /etc/vendor-bridges/picogrid-ecn.yml /etc/vendor-bridges/fabric.json5 /etc/vendor-bridges/picogrid-ecn.env; systemctl is-active vendor-bridges-picogrid-ecn.service; systemctl show -p User --value vendor-bridges-picogrid-ecn.service'
}

# One weather-station position record, published on the fabric by a client of the same
# router (the archive's own Zenoh library, from the lib/<X.Y> of the machine's Python),
# and the CoT event the gateway sends for it.
# It runs as the service's user, writing no bytecode: the installed tree stays as the
# archive made it, which install.sh compares it with when phase 13 runs again.
vg_track() {
  vm_ssh "sudo -u vendor-bridges /usr/bin/python3 -I -B - /opt/vendor-bridges/picogrid-ecn/current/lib tcp/10.0.2.2:$VG_ZENOH_PORT $VG_COT_PORT" <<'PY'
import json, socket, sys, time
sys.path.insert(0, "%s/%d.%d" % (sys.argv[1], *sys.version_info[:2]))  # lib/<X.Y>, this Python's
import zenoh
listener = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
listener.bind(("127.0.0.1", int(sys.argv[3])))
listener.settimeout(5)
conf = zenoh.Config()
conf.insert_json5("mode", '"client"')
conf.insert_json5("connect/endpoints", json.dumps([sys.argv[2]]))
session = zenoh.open(conf)
for _ in range(12):
    now = time.time()
    record = {"subsystem": "WX", "message_type": "Position", "dictionary": "weather-station",
              "timestamp": {"secs_since_epoch": int(now), "nanos_since_epoch": 0},
              "message": {"station_id": "WS-7", "latitude": -40.5, "longitude": -30.25, "altitude": 0.0}}
    session.put("zagros/tracks/wx/WS-7", json.dumps(record))
    try:
        event, _ = listener.recvfrom(65535)
    except socket.timeout:
        continue
    print(event.decode())
    break
else:
    print("no CoT event in 60 s")
session.close()
PY
}

# The bridge's service stopped, then doctor --live: its row must say so.
vg_doctor_stopped() {
  vm_ssh 'sudo systemctl stop vendor-bridges-picogrid-ecn.service'
  "${DOCTOR[@]}" --live
}

vg_pid() { vm_ssh 'systemctl show -p MainPID --value vendor-bridges-picogrid-ecn.service'; }

# Phase 13 again: the same version and configuration, so the bridge is not restarted.
vg_again() {
  local before after rc=0
  before="$(vg_pid)"
  join_13 || rc=$?
  after="$(vg_pid)"
  echo "bridge pid before $before, after $after"
  [ "$rc" = 0 ] && [ -n "$before" ] && [ "$before" != 0 ] && [ "$before" = "$after" ] && echo "the same process"
}

type_cases() {
  step phase-13-unconfigured 1 "GB-469 the vendor bridge picogrid-ecn's configuration is not supplied" -- join_13_unconfigured
  step nothing-installed 0 "absent" -- vm_ssh 'test ! -e /opt/vendor-bridges && test ! -e /etc/systemd/system/vendor-bridges-picogrid-ecn.service && echo absent'
  step router 0 -- vg_router
  step phase-13 0 "release verified:" "$VG_FILE ($VM_ARCH) sha256" "vendor-bridge-deploy.yml" "vendor-bridges-picogrid-ecn.service runs picogrid-ecn $VG_VER" "failed=0" "!fatal:" -- join_13
  step installed 0 "/opt/vendor-bridges/picogrid-ecn/$VG_VER" "USAREUR-AF/vendor-bridges@picogrid-ecn-v$VG_VER@sha256:" "/etc/vendor-bridges/fabric.json5 root:vendor-bridges 640" "/etc/vendor-bridges/picogrid-ecn.env root:vendor-bridges 640" "active" "vendor-bridges" -- vg_installed
  step bridges-a-track 0 'uid="WS-7"' 'type="a-f-G"' '<point lat="-40.5" lon="-30.25"' -- vg_track
  step doctor-live "$VG_LIVE_EXIT" "installed and running: picogrid-ecn $VG_VER" "!FAIL  vendor-bridges $NODE" -- "${DOCTOR[@]}" --live
  step phase-13-again 0 "failed=0" "!fatal:" "the same process" -- vg_again
  step doctor-live-stopped 1 "vendor-bridges-picogrid-ecn.service is inactive/dead, not active/running" -- vg_doctor_stopped
  step router-gone 0 -- vg_router_gone
}
