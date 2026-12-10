# shellcheck shell=bash disable=SC2034 # read by ops/e2e/vm/run.sh
# network-jump (ADR 1131): the network-gear jump box. Its play and role are
# goatstuff's, brought into the tree at a pinned commit as an assembled tree has
# them. The machine runs goatstuff's published connector, pinned by its index
# digest (ADR 1299 decision 5), and goatstuff's console stub, from the same
# commit, stands in for the herd console and an SSH device: it writes the test
# SPIFFE material, host key and SSH key the role requires, then serves the
# console and the device on the connector's own container network, so nothing
# listens on the machine.
GOATSTUFF_REPO="${GOATSTUFF_REPO:-https://github.com/usareur-af/goatstuff}"
GOATSTUFF_REF=673e60b5219b2ea0047e30f8196bb9cbec5afb8f
CONNECTOR_IMAGE="ghcr.io/usareur-af/herd-connector:sha-673e60b@sha256:16a3f63624b300b8b0caf7f2a963848ba03203e552dedaae914b9d88fff3ecfa"
STUB_IMAGE="ghcr.io/usareur-af/herd-console-stub:sha-673e60b@sha256:71b45f7b87d8e4aef5f0de1238f7fa9684b5b0a5166cc231735c7e9257574cd0"
CONSOLE_ID=spiffe://zagros.example.org/herd/console
CONNECTOR_ID=spiffe://zagros.example.org/herd/connector/zagros
# The stub's container name is the console's and the device's host name.
STUB=herd-console-stub
# The platform family: run.sh --family names it; else small-computer on arm64, whose
# doctor --target --live rows then say the VM is not a Pi the builder made, and on
# amd64 the family a Thor is, host-class.
VM_FAMILY="${VM_FAMILY:-$([ "$VM_ARCH" = arm64 ] && echo small-computer || echo host-class)}"
if [ "$VM_FAMILY" = small-computer ]; then
  HOST_VARS="platform_family: small-computer"
  LIVE_EXIT=1; LIVE_SAYS=("small-computer $NODE board" "small-computer $NODE root" "is not on an encrypted device")
else
  HOST_VARS="platform_family: $VM_FAMILY"
  LIVE_EXIT=0; LIVE_SAYS=("no machine of it declares the small-computer family")
fi
# The group does not take the site group's values: phase 13 mints the machine's SPIRE
# join token for <site_id>.<site_dns_zone>, so the group declares both (GB-589).
GROUP_VARS="site_id: zagros
site_dns_zone: zagros.example.org
herd_connector_enabled: true
herd_connector_image: \"$CONNECTOR_IMAGE\"
herd_connector_site: zagros
herd_connector_console_ws_url: wss://$STUB:8443/ws/gear-connector
herd_connector_console_spiffe_id: $CONSOLE_ID
herd_connector_spiffe_id: $CONNECTOR_ID"
# Phase 13's SPIRE agent reads the goatnet's SPIRE images, which a member group gets
# in its pins.yml: the goatnet's spire and spire-agent rows, kept as this checkout's
# fleet-pins.yaml has them and rendered for the group at their fleet pins (run.sh).
PUBLIC="spire spire-agent"
CONNECTOR_ROW=network-jump-connector-runs
SSH_ROW=network-jump-accepts-only-ssh
ROW_VARS=(network_jump_host="$NODE" has_network_jump_node=true)

type_tree() {
  local clone="$1" src="$WORK/goatstuff"
  git init -q "$src"
  git -C "$src" fetch -q --depth 1 "$GOATSTUFF_REPO" "$GOATSTUFF_REF"
  git -C "$src" -c advice.detachedHead=false checkout -q FETCH_HEAD
  [ "$(git -C "$src" rev-parse HEAD)" = "$GOATSTUFF_REF" ] || return 1
  cp "$src/ops/ansible/herd-connector-deploy.yml" "$clone/ops/ansible/"
  cp -R "$src/ops/ansible/roles/herd-connector" "$clone/ops/ansible/roles/"
  # Nothing may reach the jump box over the mesh (ADR 1131): join-node finishes
  # it at the address its site declares in the type's own inventory (GB-432),
  # and the mesh inventory has no line for it, as no enrolment wrote one.
  printf '[%s]\n%s ansible_host=%s\n' "$GROUP" "$NODE" "$NODE" > "$clone/ops/ansible/inventory/$SITE-network-jump.ini"
  printf '[%s]\n' "$GROUP" > "$clone/ops/ansible/inventory/mgmt-hosts-mesh.ini"
  # The site declares the LAN path its SPIRE server publishes the attestation
  # port on, and its management (GB-490, GB-491), as a site with a
  # network-jump machine must. This goatnet is one machine: no SPIRE server
  # and no NetBird management run, so phase 13 stops at the SPIRE gate.
  printf 'spire_server_bind_address: 192.0.2.10\npublic_mgmt_fqdn: netbird.zagros.example.org\n' \
    > "$clone/ops/ansible/group_vars/${SITE}_hosts/spire.yml"
}
# type_play: the type's own play, by the command phase 13 runs it with, as the
# plan prints it.
type_play() {
  local cmd
  cmd="$("${JOIN[@]}" --dry-run --from 13 --to 13 2>&1 | sed -n 's/^ok  *cmd  *//p' | grep -F 'herd-connector-deploy.yml' | head -1)"
  [ -n "$cmd" ] || { echo "the plan runs no herd-connector-deploy.yml in phase 13"; return 1; }
  bash -c "$cmd"
}

# The stub's scripts are herd-stub.sh's, which founder.sh's network-jump leg runs too.
# shellcheck source=ops/e2e/vm/herd-stub.sh
. "$(dirname "${BASH_SOURCE[0]}")/../herd-stub.sh"
stub_material() { herd_stub_material "$STUB_IMAGE" "$CONSOLE_ID" "$CONNECTOR_ID" "$STUB" | vm_ssh "sudo sh -eu"; }
console_stub() { herd_stub_run "$STUB_IMAGE" "$CONNECTOR_ID" "$STUB" | vm_ssh "sudo sh -eu"; }
other_host_key() { herd_stub_other_host_key "$STUB" | vm_ssh "sudo sh -eu"; }
declared_host_key() { herd_stub_declared_host_key | vm_ssh "sudo sh -eu"; }
host_key_mismatch() {
  local rc=0
  other_host_key
  console_stub || rc=$?
  declared_host_key || true
  return "$rc"
}

type_cases() {
  step stub-material 0 -- stub_material
  # The SPIRE gate reads the live NetBird policy for every network-jump machine
  # and the server, and this goatnet records no mesh address for them: phase 13
  # stops there, undecided, before it changes the machine.
  step phase-13-spire-gate 1 "Phase 13" "GB-491" "undecided" "!fatal:" -- "${JOIN[@]}" --from 13 --to 13
  step type-play 0 "PLAY RECAP" "!fatal:" -- type_play
  step acceptance 0 "PASS  network-jump-connector-runs" -- acceptance "$CONNECTOR_ROW" "${ROW_VARS[@]}"
  # The rule broken by hand, on the machine: the row that asks it must fail.
  step connector-stopped-caught 1 "FAIL  network-jump-connector-runs" -- \
    rows_with "$CONNECTOR_ROW" "docker stop herd-connector >/dev/null" "docker start herd-connector >/dev/null"
  step ssh-only 0 "PASS  $SSH_ROW" -- acceptance "$SSH_ROW" "${ROW_VARS[@]}"
  step listener-caught 1 "FAIL  $SSH_ROW" -- \
    rows_with "$SSH_ROW" "nohup python3 -m http.server 8080 >/dev/null 2>&1 & sleep 2" "pkill -f \"http.server 8080\""
  # Nothing listens for the stub on the machine: it runs on the connector's
  # container network, after the rows above have read the listeners.
  step console-stub 0 "PASS  hello" "PASS  shell round trip" "PASS  unsupported mode refused" "!FAIL" -- console_stub
  # The device presents a key other than the one declared for it: the session is refused.
  step host-key-mismatch-caught 1 "PASS  hello" "FAIL  shell round trip" "hostkey_mismatch" "PASS  unsupported mode refused" -- host_key_mismatch
  step doctor-live "$LIVE_EXIT" "network-jump at $SITE" "${LIVE_SAYS[@]}" -- "${DOCTOR[@]}" --live
  not_run "network-jump-node-is-on-the-mesh: it reads the mesh, which needs phase 10"
  not_run "the network-jump machine's SPIRE agent (spire-agent-deploy.yml): this goatnet has no SPIRE server and no NetBird management, so phase 13 stops at its gate (GB-491, undecided); the type's play then runs by phase 13's own command"
  not_run "the herd console itself: goatstuff's console stub stands in for it and for the SSH device"
}

# rows_with <rows> <how to break it> <how to put it back>: the rows, with one rule broken by hand.
rows_with() {
  local rows="$1" rc=0
  vm_ssh "sudo sh -c '$2'"
  acceptance "$rows" "${ROW_VARS[@]}" || rc=$?
  vm_ssh "sudo sh -c '$3'" || true
  return "$rc"
}
