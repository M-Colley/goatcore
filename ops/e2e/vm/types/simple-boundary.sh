# shellcheck shell=bash disable=SC2034 # read by ops/e2e/vm/run.sh
# simple-boundary (gate J10, ADR 1253): phase 13 runs
# simple-bn.yml from the group's simple_bn declaration, with notional input, at
# each encryption stage in turn (docs/design/simple-boundary-node.md section 4):
#   0  plain UDP to a listener on the machine itself;
#   1  a WireGuard tunnel, made by simple-bn-wg-prepare.yml, to a receiver that
#      dials it, as a receiver does;
#   2  IPsec (IKEv2, a pre-shared key, policy mode, our side the initiator) to the
#      receiver's own strongSwan gateway, with the receiver behind it.
# The far side of stages 1 and 2 is a stand-in: a network namespace on the
# machine, joined to it by a veth pair and never by the machine's own addresses.
# Nothing enrols the machine here, so its mesh interface is a stand-in too: a
# dummy wt0 with a mesh address, which the monitor binds to.
# VM_SBN_FIPS=1 adds a stage after stage 2 (every-hop design, row 2): the OpenSSL FIPS provider
# from OpenSSL's validated release built and installed on the machine
# (ops/simple-bn/fips-probe/provider.sh), monitor certificates from a CA made on the machine, and
# simple_bn_fips and simple_bn_monitor_tls declared, so phase 13 applies the role with both; then
# the monitor over TLS with a client certificate, and the host probe (fips-probe/host.sh).
# VM_FAMILY picks the family the machine declares: host-class when unset, or
# small-computer. On a small computer doctor --live's small-computer rows read the
# cloud VM as what it is, not a Pi the builder made, and fail on its board and root.
case "${VM_FAMILY:=host-class}" in
  host-class) LIVE_EXIT=0; LIVE_SAYS=() ;;
  small-computer) LIVE_EXIT=1; LIVE_SAYS=("small-computer $NODE board" "small-computer $NODE root" "is not on an encrypted device") ;;
  *) echo "vm harness: VM_FAMILY is host-class or small-computer, the families simple-boundary declares, not $VM_FAMILY" >&2; exit 2 ;;
esac
HOST_VARS="platform_family: $VM_FAMILY"
# sbn_vars <receiver's extra fields> <encryption lines>: the group's declaration.
sbn_vars() {
  printf '%s\n' "simple_bn:
  node: $NODE
  crossing: {kind: simple-bn, mode: plain}
  receiver: {label: vm-receiver, dest_env: ZAGROS_SBN_RECEIVER$1, transport: udp}
$2
  feeds: [radar-a, radar-b]
  profiles: ops/goatbuilder/overlay/simple-bn/profiles.json
  sac: 7
  input: notional"
}
GROUP_VARS="$(sbn_vars "" "  encryption: {stage: 0}")"
# The receiver's HOST:PORT, as with-secrets would export it from the store. The
# later stages change it, and export the values their declarations name.
export ZAGROS_SBN_RECEIVER=127.0.0.1:47001

type_tree() {
  mkdir -p "$1/ops/goatbuilder/overlay/simple-bn"
  printf '%s\n' '{"radar-a": {"base": "hemispheric-cuas", "title": "Radar A (notional)", "sic": 11, "src_port": 40011},' \
    ' "radar-b": {"base": "surveillance-3d", "title": "Radar B (notional)", "sic": 12, "src_port": 40012}}' > "$1/ops/goatbuilder/overlay/simple-bn/profiles.json"
}

# The mesh stand-in, and a receiver that counts ASTERIX blocks by category and
# source port: vm-receiver <address> <port> <file>.
sbn_prepare() {
  vm_ssh 'sudo sh -eux' <<'VM'
ip link add wt0 type dummy
ip addr add 100.127.0.9/32 dev wt0
ip link set wt0 up
cat > /usr/local/bin/vm-receiver <<'PY'
import collections, json, os, socket, sys, time
addr, port, out = sys.argv[1], int(sys.argv[2]), sys.argv[3]
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.bind((addr, port)); s.settimeout(1)
seen = collections.Counter(); end = time.time() + 3600
while time.time() < end:
    try:
        b, a = s.recvfrom(65535)
    except socket.timeout:
        continue
    seen["cat%03d from %d" % (b[0], a[1])] += 1
    json.dump(seen, open(out + ".tmp", "w")); os.replace(out + ".tmp", out)
PY
systemd-run --unit vm-receiver /usr/bin/python3 /usr/local/bin/vm-receiver 127.0.0.1 47001 /run/vm-receiver.json
VM
}

# sbn_declare <receiver's extra fields> <encryption lines>: the declaration at
# another stage, committed to the goatnet's source of record as an operator would.
sbn_declare() {
  sbn_vars "$1" "$2" > "ops/ansible/group_vars/$GROUP/vars.yml"
  git add -A
  git -c user.name="vm harness" -c user.email=vm@localhost -c commit.gpgsign=false commit -q -m "vm harness: simple_bn at another stage"
  git push -q origin HEAD:main
}

# The far side: a network namespace joined to the machine by a veth pair
# (10.99.0.1 ours, 10.99.0.2 theirs), with a WireGuard interface of its own
# (10.98.0.1 in the tunnel) whose key is made there. Its key files are under
# /etc/wireguard: from Ubuntu 26.04 AppArmor lets wg open key files there only.
sbn_far_side() {
  vm_ssh 'sudo sh -eux' <<'VM'
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq wireguard-tools >/dev/null
ip netns add sbnrcv
ip link add sbr0 type veth peer name sbr1
ip link set sbr1 netns sbnrcv
ip addr add 10.99.0.1/30 dev sbr0
ip link set sbr0 up
ip -n sbnrcv addr add 10.99.0.2/30 dev sbr1
ip -n sbnrcv link set sbr1 up
ip -n sbnrcv link set lo up
umask 077
mkdir -p /etc/wireguard
wg genkey > /etc/wireguard/sbnrcv.key
wg pubkey < /etc/wireguard/sbnrcv.key > /etc/wireguard/sbnrcv.pub
ip -n sbnrcv link add wgr type wireguard
ip netns exec sbnrcv wg set wgr private-key /etc/wireguard/sbnrcv.key listen-port 51900
ip -n sbnrcv addr add 10.98.0.1/30 dev wgr
ip -n sbnrcv link set wgr up
VM
}

# The receiver takes our public key from the key-exchange sheet, dials us, and
# listens on its tunnel address.
sbn_far_peer() {
  vm_ssh 'sudo sh -eux' <<'VM'
ip netns exec sbnrcv wg set wgr peer "$(wg show sbn-rcv public-key)" endpoint 10.99.0.1:51821 allowed-ips 10.98.0.2/32 persistent-keepalive 10
systemd-run --unit vm-receiver-1 ip netns exec sbnrcv /usr/bin/python3 /usr/local/bin/vm-receiver 10.98.0.1 47002 /run/vm-receiver-1.json
sleep 12
wg show sbn-rcv latest-handshakes
VM
}

# The receiver's IPsec gateway: a second strongSwan in the namespace, with its
# own /run and /etc/swanctl, the responder for our address, and the receiver
# behind it at 10.97.0.1. Our side routes that address to the gateway.
sbn_far_gateway() {
  vm_ssh 'sudo sh -eux' <<'VM'
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq charon-systemd strongswan-swanctl >/dev/null
ip -n sbnrcv link add rcv0 type dummy
ip -n sbnrcv addr add 10.97.0.1/32 dev rcv0
ip -n sbnrcv link set rcv0 up
ip route replace 10.97.0.1/32 via 10.99.0.2
mkdir -p /etc/sbnrcv/swanctl/conf.d
umask 077
head -c 24 /dev/urandom | base64 > /run/sbnrcv.psk
echo 'include conf.d/*.conf' > /etc/sbnrcv/swanctl/swanctl.conf
{
  echo 'connections {'
  echo '  gw {'
  echo '    version = 2'
  echo '    local_addrs = 10.99.0.2'
  echo '    remote_addrs = 10.99.0.1'
  echo '    proposals = aes256gcm16-prfsha384-ecp384'
  echo '    local {'
  echo '      auth = psk'
  echo '      id = 10.99.0.2'
  echo '    }'
  echo '    remote {'
  echo '      auth = psk'
  echo '      id = 10.99.0.1'
  echo '    }'
  echo '    children {'
  echo '      c {'
  echo '        local_ts = 10.97.0.1/32'
  echo '        remote_ts = 10.99.0.1/32'
  echo '        esp_proposals = aes256gcm16-ecp384'
  echo '      }'
  echo '    }'
  echo '  }'
  echo '}'
  echo 'secrets {'
  echo '  ike-gw {'
  echo '    id-1 = 10.99.0.1'
  echo '    id-2 = 10.99.0.2'
  set +x  # the key stays out of the record
  echo "    secret = \"$(cat /run/sbnrcv.psk)\""
  set -x
  echo '  }'
  echo '}'
} > /etc/sbnrcv/swanctl/conf.d/gw.conf
systemd-run --unit sbnrcv-charon ip netns exec sbnrcv unshare -m sh -c 'mount -t tmpfs tmpfs /run && mount --bind /etc/sbnrcv/swanctl /etc/swanctl && exec /usr/sbin/charon-systemd'
sleep 3
nsenter -t "$(systemctl show -p MainPID --value sbnrcv-charon)" -m -n swanctl --load-all
systemd-run --unit vm-receiver-2 ip netns exec sbnrcv /usr/bin/python3 /usr/local/bin/vm-receiver 10.97.0.1 47003 /run/vm-receiver-2.json
VM
}

# Whether the plain receiver has stopped getting blocks.
sbn_plain_silent() {
  vm_ssh 'a=$(cat /run/vm-receiver.json); sleep 6; b=$(cat /run/vm-receiver.json); [ "$a" = "$b" ] && echo "the plain receiver got nothing new"'
}

# The FIPS provider on the machine, built there from the validated release.
sbn_fips_provider() {
  vm_ssh 'sudo apt-get -o Acquire::Retries=3 install -y -qq build-essential perl curl >/dev/null' &&
    vm_ssh 'cat > /var/tmp/provider.sh' < ops/simple-bn/fips-probe/provider.sh &&
    vm_ssh 'sudo bash /var/tmp/provider.sh build /var/tmp/ossl-fips && sudo bash /var/tmp/provider.sh install /var/tmp/ossl-fips'
}

# The monitors' credentials, as an operator issues them: a CA made on the machine, the monitor's
# certificate for its mesh address, and a client certificate the role's health check and the probe present.
sbn_fips_certs() {
  vm_ssh 'sudo sh -eu' <<'VM'
d=/etc/simple-bn/tls; mkdir -p "$d"; chmod 0700 "$d"; cd "$d"
openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 7 -subj /CN=vm-monitor-ca -keyout ca.key -out monitor-ca.crt 2>/dev/null
openssl req -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -subj /CN=bn-monitor -keyout monitor.key -out m.csr 2>/dev/null
printf 'subjectAltName=IP:100.127.0.9,IP:127.0.0.1\nextendedKeyUsage=serverAuth\n' > m.ext
openssl x509 -req -in m.csr -CA monitor-ca.crt -CAkey ca.key -CAcreateserial -days 7 -extfile m.ext -out monitor.crt 2>/dev/null
openssl req -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -subj /CN=vm-checker -keyout check.key -out c.csr 2>/dev/null
printf 'extendedKeyUsage=clientAuth\n' > c.ext
openssl x509 -req -in c.csr -CA monitor-ca.crt -CAkey ca.key -CAcreateserial -days 7 -extfile c.ext -out check.crt 2>/dev/null
rm -f m.csr c.csr m.ext c.ext; chmod 0600 ./*.key
VM
}

# The host probe, read from this checkout and run on the machine as root; it changes nothing there.
sbn_fips_host_probe() {
  vm_ssh 'cat > /var/tmp/fips-host-probe.sh' < ops/simple-bn/fips-probe/host.sh &&
    vm_ssh 'sudo bash /var/tmp/fips-host-probe.sh --client-cert /etc/simple-bn/tls/check.crt --client-key /etc/simple-bn/tls/check.key'
}

# Both switches, committed beside the simple_bn declaration as an operator would.
sbn_fips_declare() {
  provider_version=$(bash ops/simple-bn/fips-probe/provider.sh version)
  printf '%s\n' "simple_bn_fips: true" "simple_bn_fips_cmvp_certificate: \"${provider_version##* }\"" \
    "simple_bn_monitor_tls: true" "simple_bn_monitor_tls_check_cert: /etc/simple-bn/tls/check.crt" \
    "simple_bn_monitor_tls_check_key: /etc/simple-bn/tls/check.key" > "ops/ansible/group_vars/$GROUP/fips.yml"
  git add -A
  git -c user.name="vm harness" -c user.email=vm@localhost -c commit.gpgsign=false commit -q -m "vm harness: simple_bn on the FIPS provider, monitor TLS"
  git push -q origin HEAD:main
}

type_cases() {
  step prepare 0 -- sbn_prepare
  step phase-13 0 "Phase 13 " "simple-bn | summary" "monitor ok on port 8740" "!fatal:" -- "${JOIN[@]}" --from 13 --to 13
  # The design's checks on the host (simple-boundary-node.md section 8).
  step services 0 "active" "!inactive" "!failed" -- vm_ssh 'systemctl is-active simple-bn-sender bn-monitor'
  step monitor 0 "ok" -- vm_ssh 'curl -fsS http://100.127.0.9:8740/healthz'
  step monitor-mesh-only 7 -- vm_ssh 'curl -fsS -m 5 http://127.0.0.1:8740/healthz'
  step receiver 0 "cat034 from 40011" "cat048 from 40011" "cat034 from 40012" "cat048 from 40012" -- vm_ssh 'sleep 5; cat /run/vm-receiver.json'
  step receiver-file-mode 0 "600 root" -- vm_ssh 'sudo stat -c "%a %U" /etc/simple-bn/receiver.env'
  # doctor --live reads the same on the machine, through the type's checks: [simple-boundary].
  step doctor-live "$LIVE_EXIT" ${LIVE_SAYS[@]+"${LIVE_SAYS[@]}"} "simple boundary $NODE" "the monitor answers on the mesh address only (100.127.0.9:8740)" "encryption stage 0" "!UNKNOWN" -- "${DOCTOR[@]}" --live
  # Run it a second time: that run must report no changes.
  step phase-13-again 0 "Phase 13 " "changed=0" "!fatal:" -- "${JOIN[@]}" --from 13 --to 13

  # Stage 1: the far side's key, the tunnel and our key, the receiver dials, then
  # the sender sends into the tunnel.
  step stage-1-far-side 0 -- sbn_far_side
  export ZAGROS_SBN_PEER_KEY; ZAGROS_SBN_PEER_KEY="$(vm_ssh 'sudo cat /etc/wireguard/sbnrcv.pub')"
  sbn_declare "" "  encryption: {stage: 1}
  wireguard:
    interface: sbn-rcv
    listen_port: 51821
    peer: {public_key_env: ZAGROS_SBN_PEER_KEY, address: 10.98.0.2/30, peer_address: 10.98.0.1}"
  step stage-1-prepare 0 "our WireGuard public key" "failed=0" -- sh -c "cd ops/ansible && ansible-playbook simple-bn-wg-prepare.yml -i inventory/mgmt-hosts.ini -e target=$GROUP"
  step stage-1-receiver-dials 0 -- sbn_far_peer
  export ZAGROS_SBN_RECEIVER=10.98.0.1:47002
  step stage-1-phase-13 0 "Phase 13 " "udp wireguard" "monitor ok on port 8740" "!fatal:" -- "${JOIN[@]}" --from 13 --to 13
  step stage-1-receiver 0 "cat034 from 40011" "cat048 from 40011" "cat034 from 40012" "cat048 from 40012" -- vm_ssh 'sleep 5; sudo cat /run/vm-receiver-1.json'
  step stage-1-plain-silent 0 "the plain receiver got nothing new" -- sbn_plain_silent
  step stage-1-doctor-live "$LIVE_EXIT" ${LIVE_SAYS[@]+"${LIVE_SAYS[@]}"} "stage 1: tunnel sbn-rcv up" "!UNKNOWN" -- "${DOCTOR[@]}" --live

  # Stage 2: IPsec to the receiver's gateway, our side the initiator.
  step stage-2-gateway 0 "loaded connection 'gw'" -- sbn_far_gateway
  export ZAGROS_SBN_PSK ZAGROS_SBN_GATEWAY=10.99.0.2 ZAGROS_SBN_SOURCE=10.99.0.1 ZAGROS_SBN_RECEIVER=10.97.0.1:47003
  ZAGROS_SBN_PSK="$(vm_ssh 'sudo cat /run/sbnrcv.psk')"
  sbn_declare ", our_source_env: ZAGROS_SBN_SOURCE" "  encryption:
    stage: 2
    ipsec: {mode: policy, initiator: true, gateway_env: ZAGROS_SBN_GATEWAY, auth: psk, psk_env: ZAGROS_SBN_PSK}"
  step stage-2-phase-13 0 "Phase 13 " "udp ipsec" "up (IKE ESTABLISHED CHILD INSTALLED" "!fatal:" -- "${JOIN[@]}" --from 13 --to 13
  step stage-2-receiver 0 "cat034 from 40011" "cat048 from 40011" "cat034 from 40012" "cat048 from 40012" -- vm_ssh 'sleep 5; sudo cat /run/vm-receiver-2.json'
  step stage-2-doctor-live "$LIVE_EXIT" ${LIVE_SAYS[@]+"${LIVE_SAYS[@]}"} "stage 2: IPsec up" "!UNKNOWN" -- "${DOCTOR[@]}" --live

  [ "${VM_SBN_FIPS:-0}" = 1 ] || return 0
  # Stage 2 on the FIPS provider, the monitor over TLS (every-hop design, row 2).
  step fips-provider 0 "provider.sh: installed" -- sbn_fips_provider
  step fips-certs 0 -- sbn_fips_certs
  sbn_fips_declare
  step fips-phase-13 0 "Phase 13 " "udp ipsec" "up (IKE ESTABLISHED CHILD INSTALLED" "CMVP certificate" "monitor ok on port 8740" "!fatal:" -- "${JOIN[@]}" --from 13 --to 13
  step fips-monitor-tls 0 "ok" -- vm_ssh 'sudo curl -fsS --cacert /etc/simple-bn/tls/monitor-ca.crt --cert /etc/simple-bn/tls/check.crt --key /etc/simple-bn/tls/check.key https://100.127.0.9:8740/healthz'
  step fips-monitor-plain-refused 0 -- vm_ssh '! curl -fsS -m 5 http://100.127.0.9:8740/healthz'
  step fips-receiver 0 "cat034 from 40011" "cat048 from 40012" -- vm_ssh 'sleep 5; sudo cat /run/vm-receiver-2.json'
  step fips-host-probe 0 "every part passed" "!FAIL" "!SKIP" -- sbn_fips_host_probe
}
