# shellcheck shell=bash disable=SC2034 # read by ops/e2e/vm/run.sh
# network-jump (ADR 1131): the network-gear jump box. Its play and role are
# goatstuff's, brought into the tree at a pinned commit as an assembled tree has
# them. herd-connector has no public image, so a public image that only stays
# running (the pause image, pinned by its index digest) stands in for it, and
# stand-in files stand in for the SPIFFE material the role requires: the run
# proves the play and the rows on a real machine, not the connector.
GOATSTUFF_REPO="${GOATSTUFF_REPO:-https://github.com/usareur-af/goatstuff}"
GOATSTUFF_REF=f878cab5cb20d541d1c13baf462ee632980fb1e4
STAND_IN_IMAGE="registry.k8s.io/pause:3.10@sha256:ee6521f290b2168b6e0935a181d4cff9be1ac3f505666ef0e3c98fae8199917a"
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
herd_connector_image: \"$STAND_IN_IMAGE\"
herd_connector_site: zagros
herd_connector_console_ws_url: wss://herd.zagros.example.org/ws/gear-connector"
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

spiffe_stand_in() {
  vm_ssh "sudo sh -eu" <<'VM'
mkdir -p /run/spiffe
for f in cert.pem key.pem spire-bundle.pem; do printf 'stand-in, not a certificate\n' > /run/spiffe/$f; done
chmod 600 /run/spiffe/key.pem
VM
}

type_cases() {
  step spiffe-stand-in 0 -- spiffe_stand_in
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
  step doctor-live "$LIVE_EXIT" "network-jump at $SITE" "${LIVE_SAYS[@]}" -- "${DOCTOR[@]}" --live
  not_run "network-jump-node-is-on-the-mesh: it reads the mesh, which needs phase 10"
  not_run "the network-jump machine's SPIRE agent (spire-agent-deploy.yml): this goatnet has no SPIRE server and no NetBird management, so phase 13 stops at its gate (GB-491, undecided); the type's play then runs by phase 13's own command"
  not_run "the connector itself: herd-connector has no public image; the pause image stands in, so its registration with the console is not run"
}

# rows_with <rows> <how to break it> <how to put it back>: the rows, with one rule broken by hand.
rows_with() {
  local rows="$1" rc=0
  vm_ssh "sudo sh -c '$2'"
  acceptance "$rows" "${ROW_VARS[@]}" || rc=$?
  vm_ssh "sudo sh -c '$3'" || true
  return "$rc"
}
