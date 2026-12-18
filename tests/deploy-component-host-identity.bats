#!/usr/bin/env bats
# deploy-component.sh confirms the host's name before it writes: every host of the
# run is asked for /etc/hostname over the transport about to be used
# (ops/scripts/lib/host_identity.py). Another name stops the whole run. A host that
# does not answer stops the deploy of its group, and a rollback moves the others.
# Only the hosts that carry the component count. Every host and credential command
# is stubbed; nothing here contacts a goatnet.

REPO_ROOT="$(cd "$BATS_TEST_DIRNAME/.." && pwd)"
DIGEST="sha256:7e577e577e577e577e577e577e577e577e577e577e577e577e577e577e577e57"

setup() {
  command -v python3 >/dev/null || skip "python3 not installed"
  python3 -c 'import yaml' 2>/dev/null || skip "PyYAML not installed"
  unset GOAT_DEPLOY_TRANSPORT_OUT GOAT_MESH_PROBE
  FIXTURE="$BATS_TEST_TMPDIR/repo"; STUBS="$BATS_TEST_TMPDIR/stubs"; BIN="$BATS_TEST_TMPDIR/bin"
  mkdir -p "$FIXTURE/ops/scripts/lib" "$FIXTURE/ops/pins" "$FIXTURE/ops/release" \
    "$FIXTURE/ops/ansible/inventory" "$FIXTURE/ops/ansible/group_vars/test_hosts" \
    "$FIXTURE/ops/ansible/group_vars/other_hosts" "$STUBS" "$BIN"
  cp "$REPO_ROOT/ops/release/ladder_gate.py" "$FIXTURE/ops/release/"
  cp "$REPO_ROOT/ops/scripts/deploy-component.sh" "$REPO_ROOT/ops/scripts/served-payloads.py" \
    "$REPO_ROOT/ops/scripts/fresh-source.sh" "$FIXTURE/ops/scripts/"
  cp "$REPO_ROOT/ops/scripts/lib/host_identity.py" "$REPO_ROOT/ops/scripts/lib/standby_judge.py" "$FIXTURE/ops/scripts/lib/"
  printf 'print("ok: signature valid")\n' > "$FIXTURE/ops/pins/generate-pins.py"
  pins "[test_hosts]" "    rollback_via: play"
  echo "widget_image: \"example/widget@$DIGEST\"" > "$FIXTURE/ops/ansible/group_vars/test_hosts/pins.yml"
  cp "$FIXTURE/ops/ansible/group_vars/test_hosts/pins.yml" "$FIXTURE/ops/ansible/group_vars/other_hosts/"
  echo 'hosts: "{{ target }}"' > "$FIXTURE/ops/ansible/widget-deploy.yml"
  printf '[test_hosts]\nhost-a ansible_host=192.0.2.1\nhost-b ansible_host=192.0.2.2\n[other_hosts]\nhost-c ansible_host=192.0.2.3\n' > "$FIXTURE/ops/ansible/inventory/mgmt-hosts.ini"
  printf '[test_hosts]\nhost-a ansible_host=100.127.0.1\nhost-b ansible_host=100.127.0.2\n' > "$FIXTURE/ops/ansible/inventory/mgmt-hosts-mesh.ini"
  # env-door.sh: this goatnet has a door while $STUBS/has-door exists.
  printf '#!/usr/bin/env bash\n[ -e "$STUBS/has-door" ]\n' > "$FIXTURE/ops/scripts/env-door.sh"
  printf '#!/usr/bin/env bash\necho x >> "$STUBS/door-calls"\n[ ! -e "$STUBS/door-says" ] || { cat "$STUBS/door-says" >&2; exit 1; }\n' > "$FIXTURE/ops/scripts/door-open.sh"
  printf '#!/usr/bin/env bash\nprintf "Profile: x\\nManagement: Disconnected\\n"\n' > "$BIN/netbird"
  # nc: the addresses in $STUBS/up answer; a line "<address> <port>" answers on that port only.
  printf '#!/usr/bin/env bash\ngrep -qxF -e "${*: -2:1}" -e "${*: -2:1} ${*: -1}" "$STUBS/up"\n' > "$BIN/nc"
  inventory '"host-a":{"router_role":"A"},"host-b":{"router_role":"B"}'
  # names: what each host answers, "<host> <its name>"; a host with no line does not
  # answer, one named UNREADABLE answers without a name, REFUSED refuses the login,
  # and NOTEMP and FULL answer and cannot make ansible's temporary directory.
  cat > "$FIXTURE/ops/scripts/with-aws" <<'SH'
#!/usr/bin/env bash
shift 2
# The hosts of an Ansible pattern: a comma list of groups and hosts.
hosts_of() {
  local t
  for t in $(printf '%s' "$1" | tr , ' '); do
    case "$t" in test_hosts) printf 'host-a\nhost-b\n' ;; other_hosts) echo host-c ;; *) echo "$t" ;; esac
  done
}
name_of() { awk -v h="$1" '$1==h{print $2}' "$STUBS/names"; }
cmd="$1"; words="$*"; pattern=""; prev=""
for w in "$@"; do
  case "$cmd:$w" in ansible:-m) pattern="$prev" ;; esac
  case "$cmd:$prev" in *ansible-preflight.sh:-l) pattern="$w" ;; esac
  prev="$w"
done
case "$cmd" in
  ansible-inventory)
    # inventory-fails-at: the number of the read that fails, counted down to it.
    if [ -e "$STUBS/inventory-fails-at" ]; then
      n=$(($(cat "$STUBS/inventory-fails-at") - 1)); echo "$n" > "$STUBS/inventory-fails-at"
      [ "$n" != 0 ] || { echo "ERROR! no inventory" >&2; exit 1; }
    fi
    cat "$STUBS/inventory" ;;
  ansible)
    kind=read; case "$words" in *GBNAME*) kind=names ;; *GBSTANDBY*) kind=standby ;; esac
    echo "$kind $pattern" >> "$STUBS/calls"; rc=0
    if [ -e "$STUBS/ansible-breaks" ] && [ "$kind" = names ]; then echo "ERROR! the inventory could not be parsed"; exit 1; fi
    for h in $(hosts_of "$pattern"); do
      n="$(name_of "$h")"
      if [ -z "$n" ]; then echo "$h | UNREACHABLE!: no route to GBNAME $h"; rc=4; continue; fi
      case "$kind" in
        names)
          if [ "$n" = REFUSED ]; then printf '%s | UNREACHABLE!: Failed to connect to the host via ssh: a banner\ngoat@192.0.2.2: Permission denied (publickey).\n' "$h"; rc=4
          elif [ "$n" = NOTEMP ]; then echo "$h | UNREACHABLE!: Failed to create temporary directory. In some cases, you may have been able to authenticate"; rc=4
          elif [ "$n" = FULL ]; then echo "$h | UNREACHABLE!: mkdir: cannot create directory: No space left on device"; rc=4
          elif [ "$n" = UNREADABLE ]; then echo "$h | FAILED | rc=1 | (stdout)  (stderr) not permitted"; rc=2
          else echo "$h | CHANGED | rc=0 | (stdout) GBNAME $n"; fi ;;
        standby)
          case "$h" in host-a) echo "$h | CHANGED | rc=0 | (stdout) GBSTANDBY false none - ADDRS 10.20.0.11" ;;
            *) echo "$h | CHANGED | rc=0 | (stdout) GBSTANDBY true streaming 10.20.0.11 ADDRS 10.20.0.12" ;; esac ;;
        read)
          if [ -e "$STUBS/no-ledger-$h" ]; then echo "$h | CHANGED | rc=0 | (stdout) NO_LEDGER"
          elif [ -e "$STUBS/row-$h" ]; then echo "$h | CHANGED | rc=0 | (stdout) $(cat "$STUBS/row-$h")"
          elif [ -e "$STUBS/rolled-$h" ]; then echo "$h | CHANGED | rc=0 | (stdout) {\"ref\":\"example/widget@sha256:00\",\"prior_ref\":\"example/widget@$DIGEST\",\"action\":\"rollback\"}"
          else echo "$h | CHANGED | rc=0 | (stdout) {\"ref\":\"example/widget@$DIGEST\",\"prior_ref\":\"example/widget@sha256:00\",\"action\":\"deploy\"}"; fi ;;
      esac
    done; exit "$rc" ;;
  ../scripts/ansible-preflight.sh)
    kind=play; case "$words" in *ghcr-pull-preflight.yml*) kind=image ;; esac
    echo "$kind $pattern $words" >> "$STUBS/calls"
    # drop-<kind>: the first such play loses its connection, and the names become these.
    if [ -e "$STUBS/drop-$kind" ]; then
      mv "$STUBS/drop-$kind" "$STUBS/names"
      printf 'host-a | UNREACHABLE!\nPLAY RECAP\nhost-a : ok=0 changed=0 unreachable=1 failed=0\n'; exit 4
    fi
    echo "PLAY RECAP"
    for h in $(hosts_of "$pattern"); do
      case "$words" in *rollback*) : > "$STUBS/rolled-$h" ;; esac
      [ "$kind" = image ] || echo "$h" >> "$STUBS/written"
      [ "$kind" = image ] || [ ! -e "$STUBS/after-$h" ] || mv "$STUBS/after-$h" "$STUBS/row-$h"
      echo "$h : ok=1 changed=1 unreachable=0 failed=0"
    done
    [ ! -e "$STUBS/swap-after-play" ] || mv "$STUBS/swap-after-play" "$STUBS/names" ;;
  *) exit 91 ;;
esac
SH
  chmod +x "$FIXTURE/ops/scripts/"*.sh "$FIXTURE/ops/scripts/with-aws" "$BIN/"*
  : > "$STUBS/up"; : > "$STUBS/calls"; : > "$STUBS/written"
  printf 'host-a host-a\nhost-b host-b\nhost-c host-c\n' > "$STUBS/names"
  git -C "$FIXTURE" init -q
  commit
}

# pins <members> <component lines> — the goatnet's groups and what the component declares.
pins() {
  cat > "$FIXTURE/ops/pins/fleet-pins.yaml" <<YAML
goatnets:
  test_site:
    members: $1
components:
  widget:
    var: widget_image
    fleet: example/widget@$DIGEST
    deploy_playbook: widget-deploy.yml
$2
YAML
}
inventory() { echo "{\"test_hosts\":{\"hosts\":[\"host-a\",\"host-b\"]},\"other_hosts\":{\"hosts\":[\"host-c\"]},\"_meta\":{\"hostvars\":{$1}}}" > "$STUBS/inventory"; }
commit() { git -C "$FIXTURE" add -A; git -C "$FIXTURE" -c user.name=t -c user.email=t@t -c commit.gpgsign=false commit -q -m fixture; }
declare_component() { pins "$@"; commit; }
down() { grep -v "^$1 " "$STUBS/names" > "$STUBS/names.new"; mv "$STUBS/names.new" "$STUBS/names"; }
named() { down "$1"; echo "$1 $2" >> "$STUBS/names"; }

deploy() {
  cd "$FIXTURE" || return
  run env PATH="$BIN:$PATH" STUBS="$STUBS" DIGEST="$DIGEST" GOAT_DEPLOY_LOG_DIR="$BATS_TEST_TMPDIR" GOAT_DOOR_RETRY_PAUSE=0 \
    GOAT_FRESH_SOURCE_TRUNK="$(git -C "$FIXTURE" rev-parse HEAD)" \
    "${BASH_UNDER_TEST:-/bin/bash}" ./ops/scripts/deploy-component.sh widget --goatnet test_site "$@"
}
kinds() { cut -d' ' -f1 "$STUBS/calls" | tr '\n' ' '; }
# row <host> <action> <its image> <the one before> [after] — the newest ledger row of a
# host, or with "after" the row it has once a play ran on it.
row() { printf '{"ref":"example/widget@sha256:%s","prior_ref":"example/widget@sha256:%s","action":"%s"}\n' "$3" "$4" "$2" > "$STUBS/${5:-row}-$1"; }
image() { printf "$1%.0s" $(seq 64); }
# written — the hosts a play ran on, in order.
written() { tr '\n' ' ' < "$STUBS/written"; }
RELEASE="    artifact_type: release"
PLAY="    rollback_via: play"

@test "every host answers on the mesh and gives its own name: the mesh, names before the play and before the ledgers" {
  printf '100.127.0.1\n100.127.0.2\n' > "$STUBS/up"
  deploy
  [ "$status" -eq 0 ]
  [[ "$output" == *"via mesh (this laptop reaches 100.127.0.1:22, 100.127.0.2:22"* ]]
  [ "$(kinds)" = "names play names read " ]
}

@test "the first host answers on the mesh and the second does not: the door, when there is one" {
  echo 100.127.0.1 > "$STUBS/up"; : > "$STUBS/has-door"
  deploy
  [ "$status" -eq 0 ]
  [[ "$output" == *"via door"* ]]
  grep -q '^play .*doors-groupvars.ini' "$STUBS/calls"
}

@test "some hosts answer on the mesh and there is no door: the mesh, and --verify-only reads the hosts that answer" {
  echo 100.127.0.1 > "$STUBS/up"; down host-b
  deploy --verify-only
  [ "$status" -ne 0 ]
  [[ "$output" == *"via mesh (no answer there from host-b;"* ]]
  [[ "$output" == *"host-a: converged on $DIGEST"* ]]
  [[ "$output" == *"host-b: NOT confirmed: no answer when its name was read"* ]]
  [[ "$output" != *"host-b: converged"* ]]
}

@test "some hosts answer on the mesh and the door does not open: a rollback goes over the mesh" {
  echo 100.127.0.1 > "$STUBS/up"; down host-b
  : > "$STUBS/has-door"; echo "door-open: closed" > "$STUBS/door-says"
  deploy --play-rollback
  [ "$status" -ne 0 ]
  [[ "$output" == *"door to test-site did not open (tried twice): door-open: closed; going over the mesh"* ]]
  [ "$(written)" = "host-a " ]
}

@test "--node chooses the transport over that machine alone" {
  echo 100.127.0.1 > "$STUBS/up"; : > "$STUBS/has-door"
  deploy --group test_hosts --node host-a
  [ "$status" -eq 0 ]
  [[ "$output" == *"via mesh (this laptop reaches 100.127.0.1:22;"* ]]
  [ ! -e "$STUBS/door-calls" ]
}

# --- a host with another name: nothing is written anywhere in the run
@test "a wrong name in a later group: no group is deployed" {
  declare_component "[test_hosts, other_hosts]" ""; named host-c other-host
  deploy
  [ "$status" -ne 0 ]
  [[ "$output" == *"host-c: NOT confirmed: the host that answered is named other-host"* ]]
  [[ "$output" == *"nothing was written on any host"* ]]
  [ "$(written)" = "" ]
}

@test "a wrong name in a later group: no group is rolled back, in either mode" {
  declare_component "[test_hosts, other_hosts]" "$PLAY"; named host-c other-host
  deploy --play-rollback
  [ "$status" -ne 0 ]; [ "$(written)" = "" ]
  declare_component "[test_hosts, other_hosts]" "$RELEASE"
  deploy --release-rollback
  [ "$status" -ne 0 ]; [ "$(written)" = "" ]
  [[ "$output" == *"nothing was written on any host"* ]]
}

@test "a host that answers and whose name cannot be read is not called silent, and stops the run" {
  named host-b UNREADABLE
  deploy
  [ "$status" -ne 0 ]
  [[ "$output" == *"host-b: NOT confirmed: it answered, but its name could not be read"* ]]
  [[ "$output" != *"no answer"* ]]
  [ "$(written)" = "" ]
  deploy --play-rollback
  [ "$status" -ne 0 ]; [ "$(written)" = "" ]
}

@test "a host that answers and refuses the login is not called silent, and stops a deploy and a rollback" {
  named host-b REFUSED
  deploy
  [ "$status" -ne 0 ]
  [[ "$output" == *"host-b: NOT confirmed: it answered, but its name could not be read"* ]]
  [[ "$output" != *"no answer"* ]]
  [ "$(written)" = "" ]
  deploy --play-rollback
  [ "$status" -ne 0 ]; [ "$(written)" = "" ]
  [[ "$output" == *"(not confirmed: host-b), so nothing was written on any host"* ]]
  [[ "$output" == *"--group <group> --node <host>; confirmed: test_hosts: host-a"* ]]
  declare_component "[test_hosts]" "$RELEASE"
  deploy --release-rollback
  [ "$status" -ne 0 ]; [ "$(written)" = "" ]
  [[ "$output" == *"--group <group> --node <host>; confirmed: test_hosts: host-a"* ]]
  # and that way goes on
  deploy --release-rollback --group test_hosts --node host-a
  [ "$status" -eq 0 ]; [ "$(written)" = "host-a " ]
}

@test "a host that answers and has a full or read-only disk is not called silent, and stops the run" {
  for what in NOTEMP FULL; do
    named host-b "$what"
    deploy --play-rollback
    [ "$status" -ne 0 ]
    [[ "$output" == *"host-b: NOT confirmed: it answered, but its name could not be read"* ]]
    [[ "$output" != *"no answer"* ]]
    [ "$(written)" = "" ]
  done
  grep -q "No space left on device" "$BATS_TEST_TMPDIR"/*.identity
}

@test "rollback's list and status with --node read that machine alone" {
  deploy --play-status --group test_hosts --node host-a
  [ "$status" -eq 0 ]
  [[ "$output" == *"host-a: runs "* ]]; [[ "$output" != *"host-b"* ]]
  declare_component "[test_hosts]" "$RELEASE"; : > "$STUBS/calls"
  deploy --release-status --group test_hosts --node host-a
  [ "$(cat "$STUBS/calls")" = "read host-a" ]
}

@test "a wrong name on a host that does not carry the component stops the run too" {
  declare_component "[test_hosts]" "    single_homed_role: A"; named host-b other-host
  deploy
  [ "$status" -ne 0 ]; [ "$(written)" = "" ]
}

@test "verify counts no ledger row from a host that gives another name" {
  named host-b host-a
  deploy --verify-only
  [ "$status" -ne 0 ]
  [[ "$output" == *"host-a: converged on $DIGEST"* ]]
  [[ "$output" == *"host-b: NOT confirmed: the host that answered is named host-a"* ]]
  [[ "$output" != *"host-b: converged"* ]]
}

# --- a host that is down
@test "a deploy with a host down: its group gets no play, the way on is named, other groups go on" {
  declare_component "[test_hosts, other_hosts]" ""; down host-b
  deploy
  [ "$status" -ne 0 ]
  [[ "$output" == *"host-b: NOT confirmed: no answer when its name was read"* ]]
  [[ "$output" == *"--group test_hosts --node <host> (answering: host-a)"* ]]
  [ "$(written)" = "host-c " ]
}

@test "a deploy with --node goes on while the other host is down" {
  down host-b
  deploy --group test_hosts --node host-a
  [ "$status" -eq 0 ]
  [ "$(written)" = "host-a " ]
}

@test "a rollback with a host down moves the others, names the one left behind and exits non-zero, in both modes" {
  declare_component "[test_hosts, other_hosts]" "$PLAY"; down host-b
  deploy --play-rollback
  [ "$status" -ne 0 ]
  [[ "$output" == *"test_hosts: left behind, NOT rolled back: host-b"* ]]
  [[ "$output" == *"host-a: rolled back"* ]]
  [ "$(written)" = "host-a host-c " ]
  : > "$STUBS/written"; rm -f "$STUBS"/rolled-*
  declare_component "[test_hosts, other_hosts]" "$RELEASE"
  deploy --release-rollback
  [ "$status" -ne 0 ]
  [[ "$output" == *"test_hosts: left behind, NOT rolled back: host-b"* ]]
  [[ "$output" == *"host-a: rolled back"* ]]
  [ "$(written)" = "host-a host-c " ]
}

@test "a rollback with --node moves that machine alone, in both modes, whether the other is up or down" {
  deploy --play-rollback --group test_hosts --node host-a
  [ "$status" -eq 0 ]; [ "$(written)" = "host-a " ]
  [[ "$output" == *"widget on test_site: host-a is on the image before"* ]]
  : > "$STUBS/written"; rm -f "$STUBS"/rolled-*; declare_component "[test_hosts]" "$RELEASE"
  deploy --release-rollback --group test_hosts --node host-a
  [ "$status" -eq 0 ]; [ "$(written)" = "host-a " ]
  [[ "$output" == *"widget on test_site: host-a is on the file before"* ]]
  [[ "$output" != *"every host"* ]]
  : > "$STUBS/written"; : > "$STUBS/calls"; rm -f "$STUBS"/rolled-*; down host-b
  deploy --release-rollback --group test_hosts --node host-a
  [ "$status" -eq 0 ]; [ "$(written)" = "host-a " ]
  ! grep -qE '^names (test_hosts|.*host-b)' "$STUBS/calls"
}

@test "another host answers after the rollback's play: its ledger row does not count, in either mode" {
  # swap-after-play: the names once the play has run.
  printf 'host-a other-host\nhost-b host-b\n' > "$STUBS/swap-after-play"
  deploy --play-rollback
  [ "$status" -ne 0 ]
  [[ "$output" == *"host-a: NOT confirmed"* ]]; [[ "$output" == *"host-b: rolled back"* ]]
  printf 'host-a host-a\nhost-b host-b\n' > "$STUBS/names"; rm -f "$STUBS"/rolled-*
  printf 'host-a other-host\nhost-b host-b\n' > "$STUBS/swap-after-play"
  declare_component "[test_hosts]" "$RELEASE"
  deploy --release-rollback
  [ "$status" -ne 0 ]
  [[ "$output" == *"host-a: NOT confirmed"* ]]; [[ "$output" == *"host-b: rolled back"* ]]
}

# --- a play rollback of one machine leaves its group on one image
@test "a play rollback with a host down, then --node on its return: refused when it would go to another image" {
  row host-a deploy "$(image 9)" "$(image 1)"; row host-b deploy "$(image 9)" "$(image 2)"; down host-b
  deploy --play-rollback
  [ "$status" -ne 0 ]; [ "$(written)" = "host-a " ]
  [[ "$output" == *"once host-b answers, take it to the same image: --group test_hosts --node <host> --to example/widget@sha256:$(image 1)"* ]]
  # host-a has moved, and host-b is back
  row host-a rollback "$(image 1)" "$(image 9)"; named host-b host-b; : > "$STUBS/written"
  deploy --play-rollback --group test_hosts --node host-b
  [ "$status" -ne 0 ]; [ "$(written)" = "" ]
  [[ "$output" == *"host-b would go back to widget@sha256:222222222222, and host-a was rolled back to widget@sha256:111111111111"* ]]
  [[ "$output" == *"nothing moved"* ]]
  # the way the refusal names
  deploy --play-rollback --group test_hosts --node host-b --to "example/widget@sha256:$(image 1)"
  [ "$(written)" = "host-b " ]
  grep '^play' "$STUBS/calls" | tail -1 | grep -q "example/widget@sha256:$(image 1)"
}

@test "a play rollback of one machine goes on when the group went back to the same image, or did not move" {
  row host-a rollback "$(image 1)" "$(image 9)"; row host-b deploy "$(image 9)" "$(image 1)"
  row host-b rollback "$(image 1)" "$(image 9)" after
  deploy --play-rollback --group test_hosts --node host-b
  [ "$status" -eq 0 ]; [ "$(written)" = "host-b " ]
  [[ "$output" != *"different images"* ]]
  # host-a did not move: the output says which image each host is on
  : > "$STUBS/written"; row host-a deploy "$(image 9)" "$(image 2)"; row host-b deploy "$(image 9)" "$(image 1)"
  row host-b rollback "$(image 1)" "$(image 9)" after
  deploy --play-rollback --group test_hosts --node host-b
  [ "$status" -eq 0 ]; [ "$(written)" = "host-b " ]
  [[ "$output" == *"test_hosts: its hosts are on different images now: host-a widget@sha256:999999999999, host-b widget@sha256:111111111111"* ]]
}

@test "the others were already rolled back to two images: the image --to names is taken, and only one a ledger names" {
  # host-c is a third host of the group here
  sed -i.bak "s/host-a\\\\nhost-b\\\\n/host-a\\\\nhost-b\\\\nhost-c\\\\n/" "$FIXTURE/ops/scripts/with-aws"
  grep -q 'host-b.nhost-c' "$FIXTURE/ops/scripts/with-aws"
  echo '{"test_hosts":{"hosts":["host-a","host-b","host-c"]},"_meta":{"hostvars":{}}}' > "$STUBS/inventory"; commit
  row host-a rollback "$(image 1)" "$(image 9)"; row host-c rollback "$(image 2)" "$(image 9)"; row host-b deploy "$(image 9)" "$(image 3)"
  deploy --play-rollback --group test_hosts --node host-b
  [ "$status" -ne 0 ]; [ "$(written)" = "" ]
  [[ "$output" == *"host-a was rolled back to widget@sha256:111111111111, host-c was rolled back to widget@sha256:222222222222"* ]]
  deploy --play-rollback --group test_hosts --node host-b --to "example/widget@sha256:$(image 5)"
  [ "$status" -ne 0 ]; [ "$(written)" = "" ]
  # its own earlier image, a third one: taken, and the output names every host's image
  row host-b rollback "$(image 3)" "$(image 9)" after
  deploy --play-rollback --group test_hosts --node host-b --to "example/widget@sha256:$(image 3)"
  [ "$status" -eq 0 ]; [ "$(written)" = "host-b " ]
  grep '^play' "$STUBS/calls" | tail -1 | grep -q "example/widget@sha256:$(image 3)"
  [[ "$output" == *"on different images now: host-a widget@sha256:111111111111, host-b widget@sha256:333333333333, host-c widget@sha256:222222222222"* ]]
}

@test "a play rollback of one machine is refused while another host cannot be read, until the image is named" {
  row host-b deploy "$(image 9)" "$(image 2)"; down host-a
  deploy --play-rollback --group test_hosts --node host-b
  [ "$status" -ne 0 ]; [ "$(written)" = "" ]
  [[ "$output" == *"the ledger of host-a could not be read"* ]]
  named host-a host-a; : > "$STUBS/no-ledger-host-a"
  deploy --play-rollback --group test_hosts --node host-b
  [ "$status" -ne 0 ]; [ "$(written)" = "" ]
  [[ "$output" == *"the ledger of host-a could not be read"* ]]
  deploy --play-rollback --group test_hosts --node host-b --to "example/widget:v1@sha256:$(image 2)"
  [ "$(written)" = "host-b " ]
}

@test "a play rollback of one machine stops when the names of the other hosts cannot be read" {
  row host-a rollback "$(image 1)" "$(image 9)"; row host-b deploy "$(image 9)" "$(image 2)"
  # The first read confirms host-b, the second the whole group.
  echo 2 > "$STUBS/inventory-fails-at"
  deploy --play-rollback --group test_hosts --node host-b
  [ "$status" -ne 0 ]; [ "$(written)" = "" ]
  [[ "$output" == *"the names of its other hosts could not be read"* ]]
}

@test "a play rollback of one machine takes the door when another host of the group is not on the mesh" {
  row host-b deploy "$(image 9)" "$(image 2)"; row host-b rollback "$(image 2)" "$(image 9)" after
  echo 100.127.0.2 > "$STUBS/up"; : > "$STUBS/has-door"
  deploy --play-rollback --group test_hosts --node host-b
  [ "$status" -eq 0 ]; [ "$(written)" = "host-b " ]
  [[ "$output" == *"via door ("* ]]
}

@test "--to is refused for another image, an unpinned one, and outside a play rollback of one machine" {
  row host-b deploy "$(image 9)" "$(image 2)"
  deploy --play-rollback --group test_hosts --node host-b --to "example/other@sha256:$(image 2)"
  [ "$status" -ne 0 ]; [[ "$output" == *"is not an image a ledger of this group names"* ]]
  # the right repository, and a digest no ledger of the group names
  deploy --play-rollback --group test_hosts --node host-b --to "example/widget@sha256:$(image 5)"
  [ "$status" -ne 0 ]
  [[ "$output" == *"--to widget@sha256:555555555555 is not an image a ledger of this group names (they name "*"widget@sha256:222222222222"* ]]
  deploy --play-rollback --group test_hosts --node host-b --to example/widget:latest
  [ "$status" -ne 0 ]; [[ "$output" == *"not an image pinned by digest"* ]]
  deploy --play-rollback --to "example/widget@sha256:$(image 2)"
  [ "$status" -ne 0 ]; [[ "$output" == *"--to names the image for a play rollback of one machine"* ]]
  deploy --group test_hosts --node host-b --to "example/widget@sha256:$(image 2)"
  [ "$status" -ne 0 ]
  [ "$(written)" = "" ]
}

# --- only the hosts that carry the component count
@test "a down host that does not carry the component leaves the run on the mesh, though there is a door" {
  sed -i.bak 's/^host-a .*/& router_role=A/; s/^host-b .*/& router_role=B/' "$FIXTURE/ops/ansible/inventory/mgmt-hosts.ini"
  declare_component "[test_hosts]" "    single_homed_role: A"; down host-b
  echo 100.127.0.1 > "$STUBS/up"; : > "$STUBS/has-door"
  deploy
  [ "$status" -eq 0 ]
  [[ "$output" == *"via mesh (this laptop reaches 100.127.0.1:22;"* ]]
  [ ! -e "$STUBS/door-calls" ]
}

@test "a down host that does not carry the component stops neither deploy nor verify" {
  declare_component "[test_hosts]" "    single_homed_role: A"; down host-b
  deploy
  [ "$status" -eq 0 ]
  [[ "$output" == *"host-b: no answer; it does not carry this component"* ]]
  [[ "$output" == *"host-a: converged on $DIGEST"* ]]
  [ "$(written)" = "host-a " ]
  deploy --verify-only
  [ "$status" -eq 0 ]
}

@test "a down host that does not carry the component stops no rollback, in both modes" {
  declare_component "[test_hosts]" "    single_homed_role: A
$PLAY"; down host-b
  deploy --play-rollback
  [ "$status" -eq 0 ]; [ "$(written)" = "host-a " ]
  : > "$STUBS/written"; rm -f "$STUBS"/rolled-*
  declare_component "[test_hosts]" "    single_homed_role: A
$RELEASE"
  deploy --release-rollback
  [ "$status" -eq 0 ]; [ "$(written)" = "host-a " ]
}

@test "a component on the one host a group variable names: the other host being down changes nothing" {
  echo 'widget_host: host-b' > "$FIXTURE/ops/ansible/group_vars/test_hosts/widget.yml"
  declare_component "[test_hosts]" "    one_host_var: widget_host"; down host-a
  deploy
  [ "$status" -eq 0 ]; [ "$(written)" = "host-b " ]
}

# --- a host that is declared and not built yet (its address is TBD_...)
@test "a host not built yet is named and left out, the others are deployed and the run ends non-zero" {
  inventory '"host-b":{"ansible_host":"TBD_HOST_B"}'; down host-b
  deploy
  [ "$status" -ne 0 ]
  [[ "$output" == *"host-b: not built yet: its address is TBD_HOST_B"* ]]
  [ "$(written)" = "host-a " ]
  [ "$(grep -c '^names .*host-b' "$STUBS/calls")" = 0 ]
  : > "$STUBS/written"
  deploy --play-rollback
  [ "$status" -ne 0 ]
  [[ "$output" == *"not built yet, left out of the rollback: host-b"* ]]
  [ "$(written)" = "host-a " ]
  rm -f "$STUBS"/rolled-*
  deploy --verify-only
  [ "$status" -ne 0 ]
  [[ "$output" == *"host-a: converged on $DIGEST"* ]]
}

@test "a host not built yet is not asked for its name, even when something at that address would answer" {
  inventory '"host-b":{"ansible_host":"TBD_HOST_B"}'
  deploy
  [ "$status" -ne 0 ]
  [[ "$output" == *"host-b: not built yet: its address is TBD_HOST_B"* ]]
  [ "$(grep -c '^names .*host-b' "$STUBS/calls")" = 0 ]
}

@test "ansible failing before it names any host stops the run: no host is called down" {
  : > "$STUBS/ansible-breaks"
  for mode in "" --play-rollback; do
    deploy $mode
    [ "$status" -ne 0 ]
    [[ "$output" == *"the hosts' names could not be read"* ]]
    [[ "$output" != *"no answer"* ]]
    [ "$(written)" = "" ]
  done
}

@test "an empty --node or --group is refused" {
  deploy --group test_hosts --node ""
  [ "$status" -ne 0 ]; [[ "$output" == *"--node needs a machine's inventory name"* ]]
  deploy --group ""
  [ "$status" -ne 0 ]; [[ "$output" == *"--group needs a group's name"* ]]
  [ ! -s "$STUBS/calls" ]
}

@test "with no nc on PATH no host is asked on the mesh, and the driver goes on without it" {
  py="$(command -v python3)"
  run env PATH="/nonexistent" "$py" "$FIXTURE/ops/scripts/lib/host_identity.py" mesh --ansible-dir "$FIXTURE/ops/ansible" --groups test_hosts
  [ "$status" -eq 0 ]
  [[ "$output" == *"none	host-a host-b" ]]
}

@test "--node on a host not built yet is refused with that reason" {
  inventory '"host-b":{"ansible_host":"TBD_HOST_B"}'; down host-b
  deploy --group test_hosts --node host-b
  [ "$status" -ne 0 ]
  [[ "$output" == *"host-b: not built yet: its address is TBD_HOST_B"* ]]
  [ "$(written)" = "" ]
}

@test "only the placeholder itself means not built: an empty, missing or other address is a host that is down" {
  down host-b
  for address in '"host-b":{"ansible_host":""}' '' '"host-b":{"ansible_host":"TBD"}' '"host-b":{"ansible_host":"host-b.invalid"}' '"host-b":{"ansible_host":"TBD_X.example"}'; do
    inventory "$address"
    deploy
    [ "$status" -ne 0 ]
    [[ "$output" == *"host-b: NOT confirmed: no answer"* ]]
    [ "$(written)" = "" ]
  done
}

# --- the names are read again after the connection dropped, and for the standby read
@test "the connection drops during the image read and another host answers: no play" {
  echo 'hosts: "{{ target }}"' > "$FIXTURE/ops/ansible/ghcr-pull-preflight.yml"; commit
  printf 'host-a other-host\nhost-b host-b\n' > "$STUBS/drop-image"
  deploy
  [ "$status" -ne 0 ]
  [[ "$output" == *"host-a: NOT confirmed: the host that answered is named other-host"* ]]
  [ "$(written)" = "" ]
}

@test "the connection drops during the play and another host answers: the play does not run again, nor on a later group" {
  declare_component "[test_hosts, other_hosts]" ""
  printf 'host-a other-host\nhost-b host-b\nhost-c host-c\n' > "$STUBS/drop-play"
  deploy
  [ "$status" -ne 0 ]
  [[ "$output" == *"its play had started and did not run again"* ]]
  [[ "$output" == *"--group test_hosts --node <host> (confirmed: host-b)"* ]]
  [[ "$output" != *"nothing changed"* ]]
  [ "$(grep -c '^play' "$STUBS/calls")" = 1 ]
  [ "$(written)" = "" ]
}

@test "the connection drops during the play and the host stays down: the note does not say that nothing changed" {
  printf 'host-b host-b\n' > "$STUBS/drop-play"
  deploy
  [ "$status" -ne 0 ]
  [[ "$output" == *"no answer from host-a, so its play had started and did not run again (log "* ]]
  [[ "$output" != *"nothing changed"* ]]
  [ "$(grep -c '^play' "$STUBS/calls")" = 1 ]
}

@test "the connection drops and the host is back with its name: the play runs once more" {
  printf 'host-a host-a\nhost-b host-b\n' > "$STUBS/drop-play"
  deploy
  [ "$status" -eq 0 ]
  [ "$(written)" = "host-a host-b " ]
}

@test "a host left out of the play while it was down is in the play again once it answers" {
  declare_component "[test_hosts]" "    single_homed_role: A"; down host-b
  printf 'host-a host-a\nhost-b host-b\n' > "$STUBS/drop-play"
  deploy
  [ "$status" -eq 0 ]
  [[ "$output" == *"test_hosts: left out of the play: host-b"* ]]
  [ "$(written)" = "host-a host-b " ]
}

@test "verify --node on a streaming standby confirms its primary before the primary's row counts" {
  declare_component "[test_hosts]" "    replicated_standby: true"; : > "$STUBS/no-ledger-host-b"
  deploy --verify-only --group test_hosts --node host-b
  [ "$status" -eq 0 ]
  [[ "$output" == *"host-b: converged through its primary host-a"* ]]
  named host-a other-host
  deploy --verify-only --group test_hosts --node host-b
  [ "$status" -ne 0 ]
}

@test "a checkout without the name check deploys nothing" {
  rm "$FIXTURE/ops/scripts/lib/host_identity.py"; commit
  deploy
  [ "$status" -ne 0 ]
  [ "$(written)" = "" ]
  GOAT_MESH_PROBE=0 deploy
  [ "$status" -ne 0 ]
  [[ "$output" == *"the hosts' names could not be read"* ]]
  [ "$(written)" = "" ]
}

@test "a door that does not open says why" {
  : > "$STUBS/has-door"
  echo "door-open: port 1 lands on other-host, not on door-target" > "$STUBS/door-says"
  deploy
  [ "$status" -ne 0 ]
  [[ "$output" == *"door to test-site did not open (tried twice): door-open: port 1 lands on other-host, not on door-target"* ]]
  [ ! -s "$STUBS/calls" ]
}

@test "child groups are read, and a host not built yet is not asked on the mesh" {
  printf '[kids]\nhost-c ansible_host=100.127.0.3 ansible_port=2222\nhost-d ansible_host=TBD_D\n[test_hosts:children]\nkids\n' >> "$FIXTURE/ops/ansible/inventory/mgmt-hosts-mesh.ini"
  printf '100.127.0.1\n100.127.0.2\n100.127.0.3 2222\n' > "$STUBS/up"
  run env PATH="$BIN:$PATH" STUBS="$STUBS" python3 "$FIXTURE/ops/scripts/lib/host_identity.py" mesh --ansible-dir "$FIXTURE/ops/ansible" --groups test_hosts
  [ "$status" -eq 0 ]
  [ "$output" = "all	100.127.0.1:22 100.127.0.2:22 100.127.0.3:2222" ]
  # The same host asked on port 22 does not answer.
  printf '100.127.0.1\n100.127.0.2\n100.127.0.3 22\n' > "$STUBS/up"
  run env PATH="$BIN:$PATH" STUBS="$STUBS" python3 "$FIXTURE/ops/scripts/lib/host_identity.py" mesh --ansible-dir "$FIXTURE/ops/ansible" --groups test_hosts
  [ "$output" = "some	host-c" ]
}

@test "--node takes a machine listed only in its type's own inventory" {
  mkdir -p "$FIXTURE/ops/goatbuilder/targets" "$FIXTURE/ops/ansible/group_vars/zagros_jump_hosts"
  printf 'type: jump\ngroup: "{site_us}_jump_hosts"\ninventory: "inventory/{site}-jump.ini"\n' > "$FIXTURE/ops/goatbuilder/targets/jump.yaml"
  printf '[zagros_jump_hosts]\njump-1 ansible_host=192.0.2.9\n' > "$FIXTURE/ops/ansible/inventory/zagros-jump.ini"
  cp "$FIXTURE/ops/ansible/group_vars/test_hosts/pins.yml" "$FIXTURE/ops/ansible/group_vars/zagros_jump_hosts/"
  echo '{"zagros_jump_hosts":{"hosts":["jump-1","jump-2"]},"_meta":{"hostvars":{}}}' > "$STUBS/inventory"
  echo 'jump-1 jump-1' >> "$STUBS/names"
  declare_component "[zagros_jump_hosts]" ""
  deploy --group zagros_jump_hosts --node jump-1
  [ "$status" -eq 0 ]
  [ "$(written)" = "jump-1 " ]
  deploy --group zagros_jump_hosts --node jump-9
  [ "$status" -ne 0 ]
  [[ "$output" == *"--node jump-9 is not a host of zagros_jump_hosts in ops/ansible/inventory/mgmt-hosts.ini or ops/ansible/inventory/zagros-jump.ini"* ]]
}
