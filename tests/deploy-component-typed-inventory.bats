#!/usr/bin/env bats
# deploy-component.sh loads a member group's typed inventory: the file its target
# type's `inventory:` names (network-jump: inventory/{site}-network-jump.ini),
# where that group's machines are listed alone. goatbuilder's transport does the
# same (crates/goatbuilder/src/push.rs, typed_inventories). Every host and
# credential command is stubbed; nothing here contacts a goatnet.

REPO_ROOT="$(cd "$BATS_TEST_DIRNAME/.." && pwd)"

setup() {
  command -v python3 >/dev/null || skip "python3 not installed"
  python3 -c 'import yaml' 2>/dev/null || skip "PyYAML not installed"
  FIXTURE="$BATS_TEST_TMPDIR/repo"
  STUBS="$BATS_TEST_TMPDIR/stubs"
  BIN="$BATS_TEST_TMPDIR/bin"
  mkdir -p "$FIXTURE/ops/scripts" "$FIXTURE/ops/pins" "$FIXTURE/ops/goatbuilder/targets" \
    "$FIXTURE/ops/ansible/inventory" "$FIXTURE/ops/ansible/group_vars/test_hosts" \
    "$FIXTURE/ops/ansible/group_vars/test_network_jump_hosts" "$STUBS" "$BIN"
  mkdir -p "$FIXTURE/ops/release" && cp "$REPO_ROOT/ops/release/ladder_gate.py" "$FIXTURE/ops/release/"
  cp "$REPO_ROOT/ops/scripts/deploy-component.sh" "$REPO_ROOT/ops/scripts/served-payloads.py" \
    "$REPO_ROOT/ops/scripts/fresh-source.sh" "$FIXTURE/ops/scripts/"
  mkdir -p "$FIXTURE/ops/scripts/lib" && cp "$REPO_ROOT/ops/scripts/lib/host_identity.py" "$FIXTURE/ops/scripts/lib/"
  printf 'print("ok: signature valid")\n' > "$FIXTURE/ops/pins/generate-pins.py"
  cat > "$FIXTURE/ops/pins/fleet-pins.yaml" <<'YAML'
goatnets:
  test_site:
    members: [test_hosts, test_network_jump_hosts]
components:
  widget:
    var: widget_image
    fleet: example/widget@sha256:7e577e577e577e577e577e577e577e577e577e577e577e577e577e577e577e57
    deploy_playbook: widget-deploy.yml
YAML
  for g in test_hosts test_network_jump_hosts; do
    echo 'widget_image: "example/widget@sha256:7e577e577e577e577e577e577e577e577e577e577e577e577e577e577e577e57"' \
      > "$FIXTURE/ops/ansible/group_vars/$g/pins.yml"
  done
  echo 'hosts: "{{ target }}"' > "$FIXTURE/ops/ansible/widget-deploy.yml"
  # The type's group is the default, {site_us}_network_jump_hosts.
  printf 'schema: goatbuilder-target/v1\ntype: network-jump\ninventory: "inventory/{site}-network-jump.ini"\n' \
    > "$FIXTURE/ops/goatbuilder/targets/network-jump.yaml"
  printf '[test_hosts]\nhost-a ansible_host=192.0.2.10\n' > "$FIXTURE/ops/ansible/inventory/mgmt-hosts.ini"
  printf '[test_network_jump_hosts]\njump-a ansible_host=192.0.2.20\n' > "$FIXTURE/ops/ansible/inventory/test-network-jump.ini"
  # No door, no mesh: the direct transport.
  printf '#!/usr/bin/env bash\nexit 1\n' > "$FIXTURE/ops/scripts/env-door.sh"
  printf '#!/usr/bin/env bash\nprintf "Profile: x\\nManagement: Disconnected\\n"\n' > "$BIN/netbird"
  # with-aws records the arguments every ansible command is given.
  cat > "$FIXTURE/ops/scripts/with-aws" <<'SH'
#!/usr/bin/env bash
shift 2
echo "$*" >> "$STUBS/args"
case "$1" in
  ansible-inventory) printf '{}\n'; exit 0 ;;
  ansible) exit 0 ;;
  ../scripts/ansible-preflight.sh) printf 'PLAY RECAP\nhost-a : ok=1 changed=1 unreachable=0 failed=0\n'; exit 0 ;;
  *) exit 91 ;;
esac
SH
  chmod +x "$FIXTURE/ops/scripts/"* "$BIN/netbird"
  git -C "$FIXTURE" init -q
  git -C "$FIXTURE" add -A
  git -C "$FIXTURE" -c user.name=t -c user.email=t@t -c commit.gpgsign=false commit -q -m fixture
}

deploy() {
  cd "$FIXTURE" || return
  run env PATH="$BIN:$PATH" STUBS="$STUBS" GOAT_DEPLOY_LOG_DIR="$BATS_TEST_TMPDIR" GOAT_MESH_PROBE=0 \
    GOAT_FRESH_SOURCE_TRUNK="$(git -C "$FIXTURE" rev-parse HEAD)" \
    /bin/bash ./ops/scripts/deploy-component.sh widget --goatnet test_site "$@"
}

@test "a typed group's own inventory is loaded beside the base inventory" {
  deploy --dry-run
  [ "$status" -eq 0 ]
  [[ "$output" == *"-i inventory/mgmt-hosts.ini -i inventory/test-network-jump.ini"* ]]
  [[ "$output" == *"via direct (mgmt-hosts.ini)"* ]]
}

@test "a typed group whose inventory file is absent adds nothing" {
  rm "$FIXTURE/ops/ansible/inventory/test-network-jump.ini"
  git -C "$FIXTURE" -c user.name=t -c user.email=t@t -c commit.gpgsign=false commit -qam "no jump inventory"
  deploy --dry-run
  [ "$status" -eq 0 ]
  [[ "$output" != *"network-jump.ini"* ]]
}
