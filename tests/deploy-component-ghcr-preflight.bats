#!/usr/bin/env bats
# deploy-component.sh runs ops/ansible/ghcr-pull-preflight.yml before a component's
# play: each target host reads the component's pinned image from ghcr.io first. A
# refusal (GB-683) fails the group with the play not run; a pass runs the play; a
# tree without the preflight play runs the play and says the read was skipped.
# Every host and credential command is stubbed; nothing here contacts a goatnet.

REPO_ROOT="$(cd "$BATS_TEST_DIRNAME/.." && pwd)"
REF="example/widget@sha256:7e577e577e577e577e577e577e577e577e577e577e577e577e577e577e577e57"

setup() {
  command -v python3 >/dev/null || skip "python3 not installed"
  python3 -c 'import yaml' 2>/dev/null || skip "PyYAML not installed"
  FIXTURE="$BATS_TEST_TMPDIR/repo"
  STUBS="$BATS_TEST_TMPDIR/stubs"
  BIN="$BATS_TEST_TMPDIR/bin"
  mkdir -p "$FIXTURE/ops/scripts" "$FIXTURE/ops/pins" "$FIXTURE/ops/release" \
    "$FIXTURE/ops/ansible/group_vars/test_hosts" "$FIXTURE/ops/ansible/inventory" "$STUBS" "$BIN"
  cp "$REPO_ROOT/ops/release/ladder_gate.py" "$FIXTURE/ops/release/"
  mkdir -p "$FIXTURE/ops/scripts/lib" && cp "$REPO_ROOT/ops/scripts/lib/host_identity.py" "$FIXTURE/ops/scripts/lib/"
  cp "$REPO_ROOT/ops/scripts/deploy-component.sh" "$REPO_ROOT/ops/scripts/served-payloads.py" \
    "$REPO_ROOT/ops/scripts/fresh-source.sh" "$FIXTURE/ops/scripts/"
  printf 'print("ok: signature valid")\n' > "$FIXTURE/ops/pins/generate-pins.py"
  cat > "$FIXTURE/ops/pins/fleet-pins.yaml" <<YAML
goatnets:
  test_site:
    members: [test_hosts]
components:
  widget:
    var: widget_image
    fleet: $REF
    deploy_playbook: widget-deploy.yml
YAML
  echo "widget_image: \"$REF\"" > "$FIXTURE/ops/ansible/group_vars/test_hosts/pins.yml"
  echo 'hosts: "{{ target }}"' > "$FIXTURE/ops/ansible/widget-deploy.yml"
  echo 'hosts: "{{ target | mandatory }}"' > "$FIXTURE/ops/ansible/ghcr-pull-preflight.yml"
  # --node is checked against the base inventory: the node is a host of the group.
  printf '[test_hosts]\nhost-a\n' > "$FIXTURE/ops/ansible/inventory/mgmt-hosts.ini"
  printf '#!/usr/bin/env bash\nprintf "Profile: x\\nManagement: Disconnected\\n"\n' > "$BIN/netbird"
  # with-aws: logs "ghcr <args>" for the image read and "play <args>" for the play.
  # The Nth read's outcome is line N of $STUBS/ghcr (the last line past the end):
  # ok | refused | unreachable | error (an ERROR! with no line the run quotes) | ninth (host-1
  # unreachable, host-9 refused: a recap longer than eight rows) | mixed (host-a refused,
  # host-b unreachable).
  cat > "$FIXTURE/ops/scripts/with-aws" <<'SH'
#!/usr/bin/env bash
shift 2
case "$1" in
  ansible-inventory) cat "$STUBS/inventory"; exit 0 ;;
  ansible)
    # The hosts' names (lib/host_identity.py), read before any write and any ledger.
    case "$*" in *GBNAME*) for h in host-a; do echo "$h | CHANGED | rc=0 >> GBNAME $h"; done; exit 0 ;; esac
    cat "$STUBS/rows"; exit 0 ;;
  ../scripts/ansible-preflight.sh)
    if printf '%s\n' "$@" | grep -qx ghcr-pull-preflight.yml; then
      echo "ghcr $*" >> "$STUBS/calls"
      n="$(grep -c '^ghcr ' "$STUBS/calls")"
      outcome="$(sed -n "${n}p" "$STUBS/ghcr" 2>/dev/null)"; [ -n "$outcome" ] || outcome="$(tail -1 "$STUBS/ghcr" 2>/dev/null)"
      case "${outcome:-ok}" in
        refused) printf 'fatal: [host-a]: FAILED! => {"msg": "GB-683: host-a cannot read %s from ghcr.io (denied)."}\nPLAY RECAP\nhost-a : ok=2 changed=0 unreachable=0 failed=1\n' "$REF"; exit 2 ;;
        unreachable) printf 'fatal: [host-b]: UNREACHABLE! => {"msg": "Connection timed out"}\nPLAY RECAP\nhost-a : ok=3 changed=0 unreachable=0 failed=0\nhost-b : ok=0 changed=0 unreachable=1 failed=0\n'; exit 4 ;;
        error) printf 'ERROR! the playbook could not be loaded\n'; exit 1 ;;
        mixed) printf 'fatal: [host-a]: FAILED! => {"msg": "GB-683: host-a cannot read %s from ghcr.io (denied)."}\nfatal: [host-b]: UNREACHABLE! => {"msg": "Connection timed out"}\nPLAY RECAP\nhost-a : ok=2 changed=0 unreachable=0 failed=1\nhost-b : ok=0 changed=0 unreachable=1 failed=0\n' "$REF"; exit 2 ;;
        ninth) printf 'fatal: [host-1]: UNREACHABLE! => {"msg": "Connection timed out"}\nfatal: [host-9]: FAILED! => {"msg": "GB-683: host-9 cannot read %s from ghcr.io (denied)."}\nPLAY RECAP\n' "$REF"
          printf 'host-1 : ok=0 changed=0 unreachable=1 failed=0\n'
          for h in 2 3 4 5 6 7 8; do printf 'host-%s : ok=3 changed=0 unreachable=0 failed=0\n' "$h"; done
          printf 'host-9 : ok=2 changed=0 unreachable=0 failed=1\n'; exit 2 ;;
        *) printf 'PLAY RECAP\nhost-a : ok=3 changed=0 unreachable=0 failed=0\n'; exit 0 ;;
      esac
    fi
    echo "play $*" >> "$STUBS/calls"
    printf 'PLAY RECAP\nhost-a : ok=1 changed=1 unreachable=0 failed=0\n'; exit 0 ;;
  *) exit 91 ;;
esac
SH
  chmod +x "$FIXTURE/ops/scripts/"* "$BIN/netbird"
  printf '%s\n' '{"test_hosts":{"hosts":["host-a"]},"_meta":{"hostvars":{"host-a":{"router_role":"A"}}}}' > "$STUBS/inventory"
  printf 'host-a | CHANGED | rc=0 >> {"ref":"%s","action":"deploy"}\n' "$REF" > "$STUBS/rows"
}

commit_fixture() {
  git -C "$FIXTURE" init -q
  git -C "$FIXTURE" add -A
  git -C "$FIXTURE" -c user.name=t -c user.email=t@t -c commit.gpgsign=false commit -q -m fixture
}

deploy() {
  commit_fixture
  cd "$FIXTURE" || return
  run env PATH="$BIN:$PATH" STUBS="$STUBS" REF="$REF" GOAT_DEPLOY_LOG_DIR="$BATS_TEST_TMPDIR" \
    GOAT_DOOR_RETRY_PAUSE=0 GOAT_FRESH_SOURCE_TRUNK="$(git -C "$FIXTURE" rev-parse HEAD)" \
    "${BASH_UNDER_TEST:-/bin/bash}" ./ops/scripts/deploy-component.sh widget --goatnet test_site "$@"
}

kinds() { [ -f "$STUBS/calls" ] && cut -d' ' -f1 "$STUBS/calls" | tr '\n' ' '; }

@test "a refused image read fails the group with GB-683, and the play never runs" {
  echo refused > "$STUBS/ghcr"
  deploy
  [ "$status" -ne 0 ]
  [[ "$output" == *"GB-683: host-a cannot read $REF"* ]]
  [[ "$output" == *"its play did not run and nothing changed"* ]]
  [ "$(kinds)" = "ghcr " ]
}

@test "a readable image is read first, limited to the group, then the play runs" {
  deploy
  [ "$status" -eq 0 ]
  [ "$(kinds)" = "ghcr play " ]
  grep -q -- '-e target=test_hosts -e ghcr_preflight_var=widget_image -l test_hosts$' "$STUBS/calls"
}

@test "a named node limits the image read to that node" {
  deploy --group test_hosts --node host-a
  [ "$status" -eq 0 ]
  head -1 "$STUBS/calls" | grep -q -- '-l host-a$'
  ! head -1 "$STUBS/calls" | grep -q -- '-l test_hosts'
}

@test "a tree without the preflight play skips the read and says so" {
  rm "$FIXTURE/ops/ansible/ghcr-pull-preflight.yml"
  deploy
  [ "$status" -eq 0 ]
  [[ "$output" == *"the hosts' read of the pinned image is skipped"* ]]
  [ "$(kinds)" = "play " ]
}

@test "a dry run shows the image read before the play and runs nothing" {
  deploy --dry-run
  [ "$status" -eq 0 ]
  read_line="$(printf '%s\n' "$output" | grep -n 'DRY: first .*ghcr-pull-preflight.yml' | cut -d: -f1)"
  play_line="$(printf '%s\n' "$output" | grep -n 'DRY: .*widget-deploy.yml' | head -1 | cut -d: -f1)"
  [ -n "$read_line" ] && [ -n "$play_line" ] && [ "$read_line" -lt "$play_line" ]
  printf '%s\n' "$output" | grep 'DRY: first' | grep -q -- '-l test_hosts'
  [ ! -s "$STUBS/calls" ]
}

@test "a dropped connection during the read re-opens the transport and reads once more" {
  printf 'unreachable\nok\n' > "$STUBS/ghcr"
  deploy
  [ "$status" -eq 0 ]
  [[ "$output" == *"the connection dropped during the image read"* ]]
  [ "$(kinds)" = "ghcr ghcr play " ]
}

@test "a read failed only by an unreachable host does not stop the play" {
  echo unreachable > "$STUBS/ghcr"
  deploy
  [[ "$output" == *"a host was unreachable during the image read, and no host was refused; the play runs"* ]]
  [ "$(kinds)" = "ghcr ghcr play " ]
}

@test "a refusal on the ninth host fails the group even with another host unreachable" {
  echo ninth > "$STUBS/ghcr"
  deploy
  [ "$status" -ne 0 ]
  [[ "$output" == *"GB-683: host-9 cannot read $REF"* ]]
  [[ "$output" == *"its play did not run and nothing changed"* ]]
  [[ "$output" != *"no host was refused"* ]]
  [[ "$(kinds)" != *play* ]]
}

@test "a host refused on the first read fails the group, and the read is not tried again" {
  # Read again, host-a would show as unreachable (line 2) and the refusal would be lost.
  printf 'mixed\nunreachable\n' > "$STUBS/ghcr"
  deploy
  [ "$status" -ne 0 ]
  [[ "$output" == *"GB-683: host-a cannot read $REF"* ]]
  [[ "$output" == *"its play did not run and nothing changed"* ]]
  [ "$(kinds)" = "ghcr " ]
}

@test "a failed read with no line to quote fails the group, and the run goes on to verify" {
  echo error > "$STUBS/ghcr"
  deploy
  [ "$status" -eq 1 ]
  [[ "$output" == *"its play did not run and nothing changed"* ]]
  [[ "$output" == *"converged"* ]]
  [ "$(kinds)" = "ghcr " ]
}

@test "GOAT_DEPLOY_TRANSPORT_RETRY=0 reads once" {
  echo unreachable > "$STUBS/ghcr"
  GOAT_DEPLOY_TRANSPORT_RETRY=0 deploy
  [ "$(kinds)" = "ghcr play " ]
}
