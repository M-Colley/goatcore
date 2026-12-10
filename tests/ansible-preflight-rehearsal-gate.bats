#!/usr/bin/env bats
# SPDX-License-Identifier: Apache-2.0
#
# ansible-preflight.sh refuses any run that targets a host of a goatnet a
# passing rehearsal record governs while that host's effective image variable
# for a recorded component (as ansible-inventory resolves it with the run's -i,
# -l and -e) is a digest the record did not test or roll back to (GB-397),
# whatever the play. It fails closed on records it cannot trust and on a gated
# variable the inventory does not define. The guard is loaded out of
# the real script so the test cannot drift.

setup() {
  command -v python3 >/dev/null || skip "python3 not installed"
  python3 -c 'import yaml' 2>/dev/null || skip "PyYAML not installed"
  command -v ansible-inventory >/dev/null || skip "ansible-inventory not installed"
  SCRIPT="$BATS_TEST_DIRNAME/../ops/scripts/ansible-preflight.sh"
  GUARD="$BATS_TEST_TMPDIR/guard.sh"
  sed -n '/^goat_rehearsal_gate() {/,/^}/p' "$SCRIPT" > "$GUARD"
  [ -s "$GUARD" ]
  R="$BATS_TEST_TMPDIR/repo"
  A="$R/ops/ansible"
  mkdir -p "$R/ops/release/rehearsals" "$R/ops/pins" "$A/inventory"
  for g in zagros_dev_hosts zagros_dev_b_hosts zagros_hosts; do mkdir -p "$A/group_vars/$g"; done
  cp "$BATS_TEST_DIRNAME/../ops/release/ladder_gate.py" "$BATS_TEST_DIRNAME/../ops/release/rehearsal_gate.py" "$R/ops/release/"
  printf 'rungs: []\nrehearsals: required\n' > "$R/ops/release/ladder.yaml"
  cat > "$R/ops/pins/fleet-pins.yaml" <<'YAML'
goatnets:
  zagros_dev: {members: [zagros_dev_hosts, zagros_dev_b_hosts]}
  zagros: {members: [zagros_hosts]}
components:
  idp: {var: idp_image, fleet: "example/idp@sha256:aaaa", deploy_playbook: idp-deploy.yml}
  router: {var: router_image, fleet: "example/router@sha256:a3a3", deploy_playbook: router-deploy.yml}
  other: {var: other_image, fleet: "example/other@sha256:cccc", deploy_playbook: other-deploy.yml}
YAML
  H=$(printf 'b%.0s' $(seq 64)); E=$(printf 'e%.0s' $(seq 64)); AA=$(printf 'a%.0s' $(seq 64)); H3=$(printf '3%.0s' $(seq 64))
  cat > "$R/ops/release/rehearsals/wave1.yaml" <<YAML
rehearsal: wave1
result: pass
recorded: "2026-12-10"
goatnets: [zagros_dev]
components:
  idp: {digest: "sha256:$H", rollback: ["sha256:$AA"], evidence: lab job}
  router: {digest: "sha256:$H3"}
YAML
  pins zagros_dev_hosts "$H" "$H3"
  pins zagros_hosts "$E" "$E"
  pins zagros_dev_b_hosts "$H" "$H3"
  printf '[zagros_dev_hosts]\ndev-01 ansible_host=192.0.2.10\n\n[zagros_dev_b_hosts]\ndev-b-01 ansible_host=192.0.2.11\n\n[zagros_hosts]\nprod-01 ansible_host=192.0.2.20\n' > "$A/inventory/hosts.ini"
  printf '[relay_hosts]\nrelay-01 ansible_host=192.0.2.30\n' > "$A/inventory/relay.ini"
}

pins() {
  printf 'idp_image: "example/idp@sha256:%s"\nrouter_image: "example/router@sha256:%s"\nother_image: "example/other@sha256:dddd"\n' \
    "$2" "$3" > "$A/group_vars/$1/pins.yml"
}

run_gate() {
  run env -i PATH="$PATH" REPO_ROOT="$R" "$@" bash -c 'cd "$2" && . "$1" && shift 2 && goat_rehearsal_gate "$@" && echo passed' _ "$GUARD" "$A" "${ARGS[@]}"
}

@test "the gate is called right after the ladder gate, before the staleness bypass" {
  run grep -c '^goat_rehearsal_gate "\$@"$' "$SCRIPT"
  [ "$output" = 1 ]
  ladder_line=$(grep -n '^goat_ladder_gate "\$@"$' "$SCRIPT" | cut -d: -f1)
  gate_line=$(grep -n '^goat_rehearsal_gate "\$@"$' "$SCRIPT" | cut -d: -f1)
  bypass_line=$(grep -n 'GOAT_SKIP_ANSIBLE_PREFLIGHT:-}" = "1"' "$SCRIPT" | head -1 | cut -d: -f1)
  [ "$gate_line" -eq $((ladder_line + 1)) ]
  [ "$gate_line" -lt "$bypass_line" ]
}

@test "pins that match the record pass, for any play" {
  ARGS=(-i inventory/hosts.ini any-play.yml -e target=zagros_dev_hosts)
  run_gate
  [ "$status" -eq 0 ]
  [[ "$output" == *"idp"*"is the digest wave1 rehearsed"* ]]
  [[ "$output" == *passed* ]]
}

@test "a pinned digest that differs from the record is refused, whatever the play" {
  pins zagros_dev_hosts "$E" "$H3"
  ARGS=(-i inventory/hosts.ini other-deploy.yml -l zagros_dev_hosts)
  run_gate
  [ "$status" -ne 0 ]
  [[ "$output" == *"GB-397 rehearsal: idp on dev-01 (zagros_dev_hosts) is pinned to sha256:$E"* ]]
  [[ "$output" == *"rehearsed sha256:$H"* ]]
  [[ "$output" == *"Nothing was run"* ]]
  [[ "$output" != *passed* ]]
}

@test "every mismatch is named, not only the first" {
  pins zagros_dev_hosts "$E" "$E"
  ARGS=(-i inventory/hosts.ini site.yml -e target=zagros_dev_hosts)
  run_gate
  [ "$status" -ne 0 ]
  [[ "$output" == *"idp on dev-01 (zagros_dev_hosts) is pinned to sha256:$E"* ]]
  [[ "$output" == *"router on dev-01 (zagros_dev_hosts) is pinned to sha256:$E"* ]]
}

@test "a rollback digest passes, pinned or as an -e override" {
  pins zagros_dev_hosts "$AA" "$H3"
  ARGS=(-i inventory/hosts.ini idp-deploy.yml -e target=zagros_dev_hosts)
  run_gate
  [ "$status" -eq 0 ]
  [[ "$output" == *"rollback digest"* ]]
  pins zagros_dev_hosts "$H" "$H3"
  ARGS=(-i inventory/hosts.ini idp-deploy.yml -e target=zagros_dev_hosts -e "idp_image=example/idp@sha256:$AA")
  run_gate
  [ "$status" -eq 0 ]
}

@test "an -e override of a recorded image variable is what is judged" {
  ARGS=(-i inventory/hosts.ini idp-deploy.yml -e target=zagros_dev_hosts -e "idp_image=x@sha256:$E")
  run_gate
  [ "$status" -ne 0 ]
  [[ "$output" == *"is pinned to sha256:$E"* ]]
}

@test "no record for the goatnet passes" {
  ARGS=(-i inventory/hosts.ini idp-deploy.yml -e target=zagros_hosts)
  run_gate
  [ "$status" -eq 0 ]
  [[ "$output" == *passed* ]]
}

@test "a gated variable the inventory does not define refuses, naming it (B7)" {
  printf 'other_image: "example/other@sha256:dddd"\n' > "$A/group_vars/zagros_dev_b_hosts/pins.yml"
  ARGS=(-i inventory/hosts.ini idp-deploy.yml -l zagros_dev_b_hosts)
  run_gate
  [ "$status" -ne 0 ]
  [[ "$output" == *"idp on dev-b-01 (zagros_dev_b_hosts): idp_image is not defined in the inventory"* ]]
}

@test "group_vars/all supplies the value when the group does not pin it, and is judged (B7)" {
  printf 'other_image: "example/other@sha256:dddd"\n' > "$A/group_vars/zagros_dev_b_hosts/pins.yml"
  mkdir -p "$A/group_vars/all"
  printf 'idp_image: "example/idp@sha256:%s"\nrouter_image: "example/router@sha256:%s"\n' "$E" "$H3" > "$A/group_vars/all/images.yml"
  ARGS=(-i inventory/hosts.ini idp-deploy.yml -l zagros_dev_b_hosts)
  run_gate
  [ "$status" -ne 0 ]
  [[ "$output" == *"idp on dev-b-01 (zagros_dev_b_hosts) is pinned to sha256:$E"* ]]
}

@test "the newest passing record wins; failed records are ignored" {
  cat > "$R/ops/release/rehearsals/wave1-rerun.yaml" <<YAML
rehearsal: wave1-rerun
result: pass
recorded: "2026-12-11"
goatnets: [zagros_dev]
components:
  idp: {digest: "sha256:$E"}
YAML
  cat > "$R/ops/release/rehearsals/wave1-bad.yaml" <<YAML
rehearsal: wave1-bad
result: fail
recorded: "2026-12-12"
goatnets: [zagros_dev]
components:
  idp: {digest: "sha256:$H"}
YAML
  ARGS=(-i inventory/hosts.ini idp-deploy.yml -e target=zagros_dev_hosts)
  run_gate
  [ "$status" -ne 0 ]
  [[ "$output" == *"wave1-rerun"*"rehearsed sha256:$E"* ]]
}

@test "a check-only run is not judged" {
  pins zagros_dev_hosts "$E" "$E"
  ARGS=(-i inventory/hosts.ini idp-deploy.yml -e target=zagros_dev_hosts --syntax-check)
  run_gate
  [ "$status" -eq 0 ]
}

@test "deploy-component's GOAT_LADDER_CHECKED does not skip it" {
  pins zagros_dev_hosts "$E" "$H3"
  ARGS=(-i inventory/hosts.ini idp-deploy.yml -e target=zagros_dev_hosts)
  run_gate GOAT_LADDER_CHECKED=1
  [ "$status" -ne 0 ]
}

@test "a host-only limit is judged on the host's goatnet" {
  pins zagros_dev_hosts "$E" "$H3"
  ARGS=(-i inventory/hosts.ini idp-deploy.yml -l dev-01)
  run_gate
  [ "$status" -ne 0 ]
  [[ "$output" == *"idp on dev-01 (zagros_dev_hosts) is pinned to sha256:$E"* ]]
}

@test "a decoy group in -e does not hide the host -l targets (B5)" {
  pins zagros_dev_hosts "$E" "$H3"
  ARGS=(-i inventory/hosts.ini idp-deploy.yml -e target=zagros_hosts:dev-01 -l dev-01)
  run_gate
  [ "$status" -ne 0 ]
  [[ "$output" == *"dev-01 (zagros_dev_hosts) is pinned to sha256:$E"* ]]
  ARGS=(-i inventory/hosts.ini idp-deploy.yml -e target=dev-01 -l dev-01 -e fed_edge_group=zagros_hosts)
  run_gate
  [ "$status" -ne 0 ]
  [[ "$output" == *"dev-01 (zagros_dev_hosts) is pinned to sha256:$E"* ]]
}

@test "-e@file and -eVAR= overrides are applied as Ansible applies them (B4)" {
  printf 'idp_image: "x@sha256:%s"\n' "$E" > "$A/ov.yml"
  ARGS=(-i inventory/hosts.ini idp-deploy.yml -l zagros_dev_hosts -e@ov.yml)
  run_gate
  [ "$status" -ne 0 ]
  [[ "$output" == *"is pinned to sha256:$E"* ]]
  ARGS=(-i inventory/hosts.ini idp-deploy.yml -l zagros_dev_hosts "-eidp_image=x@sha256:$E")
  run_gate
  [ "$status" -ne 0 ]
  [[ "$output" == *"is pinned to sha256:$E"* ]]
}

@test "an inventory directory, an inline -i list and the ansible.cfg inventory are resolved (B8)" {
  pins zagros_dev_hosts "$E" "$H3"
  ARGS=(-i inventory idp-deploy.yml -l dev-01)
  run_gate
  [ "$status" -ne 0 ]
  [[ "$output" == *"dev-01 (zagros_dev_hosts) is pinned to sha256:$E"* ]]
  printf '[defaults]\ninventory = inventory/hosts.ini\n' > "$A/ansible.cfg"
  ARGS=(idp-deploy.yml -l dev-01)
  run_gate ANSIBLE_CONFIG="$A/ansible.cfg"
  [ "$status" -ne 0 ]
  [[ "$output" == *"dev-01 (zagros_dev_hosts) is pinned to sha256:$E"* ]]
  ARGS=(-i dev-01, idp-deploy.yml)
  run_gate
  [ "$status" -eq 0 ]
}

@test "a run that targets no host of a governed goatnet passes" {
  pins zagros_dev_hosts "$E" "$E"
  ARGS=(-i inventory/hosts.ini idp-deploy.yml -l prod-01)
  run_gate
  [ "$status" -eq 0 ]
  [[ "$output" == *passed* ]]
}

@test "no rehearsals key and no records directory: no records configured, passes" {
  rm -rf "$R/ops/release/rehearsals"; printf 'rungs: []\n' > "$R/ops/release/ladder.yaml"
  pins zagros_dev_hosts "$E" "$E"
  ARGS=(-i inventory/hosts.ini idp-deploy.yml -e target=zagros_dev_hosts)
  run_gate
  [ "$status" -eq 0 ]
  [[ "$output" == *passed* ]]
}

@test "rehearsals: required with a missing (or misspelled) directory refuses" {
  mv "$R/ops/release/rehearsals" "$R/ops/release/rehearsal"
  ARGS=(-i inventory/hosts.ini idp-deploy.yml -e target=zagros_dev_hosts)
  run_gate
  [ "$status" -ne 0 ]
  [[ "$output" == *"rehearsals: required, but ops/release/rehearsals does not exist"* ]]
}

@test "rehearsals: required with an empty directory refuses" {
  rm -f "$R/ops/release/rehearsals/"*
  ARGS=(-i inventory/hosts.ini idp-deploy.yml -e target=zagros_dev_hosts)
  run_gate
  [ "$status" -ne 0 ]
  [[ "$output" == *"holds no record"* ]]
}

@test "a record with a misspelled result refuses" {
  sed -i.bak 's/^result: pass/result: passed/' "$R/ops/release/rehearsals/wave1.yaml"; rm -f "$R/ops/release/rehearsals/"*.bak
  ARGS=(-i inventory/hosts.ini idp-deploy.yml -e target=zagros_dev_hosts)
  run_gate
  [ "$status" -ne 0 ]
  [[ "$output" == *"result 'passed' is not one of"* ]]
}

@test "a record naming an unknown goatnet or component refuses" {
  sed -i.bak 's/goatnets: \[zagros_dev\]/goatnets: [zagros-dev]/' "$R/ops/release/rehearsals/wave1.yaml"; rm -f "$R/ops/release/rehearsals/"*.bak
  ARGS=(-i inventory/hosts.ini idp-deploy.yml -e target=zagros_dev_hosts)
  run_gate
  [ "$status" -ne 0 ]
  [[ "$output" == *"goatnet zagros-dev is not a goatnet"* ]]
  sed -i.bak -e 's/goatnets: \[zagros-dev\]/goatnets: [zagros_dev]/' -e 's/^  router:/  routr:/' "$R/ops/release/rehearsals/wave1.yaml"; rm -f "$R/ops/release/rehearsals/"*.bak
  run_gate
  [ "$status" -ne 0 ]
  [[ "$output" == *"component routr is not a component"* ]]
}

@test "a record that is not YAML, or lacks a field, refuses without a traceback" {
  printf 'rehearsal: [broken\n' > "$R/ops/release/rehearsals/broken.yaml"
  ARGS=(-i inventory/hosts.ini idp-deploy.yml -e target=zagros_dev_hosts)
  run_gate
  [ "$status" -ne 0 ]
  [[ "$output" == *"broken.yaml: not YAML"* ]]
  [[ "$output" != *Traceback* ]]
  printf 'rehearsal: x\nresult: pass\n' > "$R/ops/release/rehearsals/broken.yaml"
  run_gate
  [ "$status" -ne 0 ]
  [[ "$output" == *"broken.yaml: a record needs recorded"* ]]
}

@test "an exported variable never narrows a run with no -l (B9)" {
  pins zagros_dev_hosts "$E" "$H3"
  ARGS=(-i inventory/hosts.ini idp-deploy.yml -e target=zagros_dev_hosts)
  run_gate GOAT_REHEARSAL_GROUP=zagros_hosts
  [ "$status" -ne 0 ]
  [[ "$output" == *"dev-01 (zagros_dev_hosts) is pinned to sha256:$E"* ]]
}

@test "a run limited to another goatnet's group is not refused for this one's pin" {
  pins zagros_dev_hosts "$E" "$H3"
  ARGS=(-i inventory/hosts.ini idp-deploy.yml -e target=zagros_hosts -l zagros_hosts)
  run_gate
  [ "$status" -eq 0 ]
}

@test "deploy-component.sh limits every -e-targeted play to its group" {
  DC="$BATS_TEST_DIRNAME/../ops/scripts/deploy-component.sh"
  grep -q '^if \[ -n "\$HOSTS_VAR" \]; then GROUP_LIMIT=1; fi$' "$DC"
  [ "$(grep -cE '^[[:space:]]+\.\./scripts/ansible-preflight\.sh \$INV\$PLAY_INV "\$PLAY_WORD" \$\{TARGET_FLAG\}"\$G" \$\{GROUP_LIMIT:\+-l "\$G"\}' "$DC")" -eq 3 ]
  grep -q 'THEN_LIMIT=(-l "$G")' "$DC"
}
