#!/usr/bin/env bats

# Tests for ops/ci/check-compose-security-profile.sh.

REPO_ROOT="$(cd "$BATS_TEST_DIRNAME/.." && pwd)"
SUBJECT="$REPO_ROOT/ops/ci/check-compose-security-profile.sh"

setup() {
  root="$BATS_TEST_TMPDIR/tree"
  mkdir -p "$root/ops/ansible/roles/r/templates" "$root/ops/ansible/roles/r/defaults" "$root/ops/ci" "$root/ops/compose/x"
  : >"$root/ops/ci/compose-security-profile.allow"
  printf 'r_service_profile: false\nr_service_profile_pids_limit:\n  a: 128\n' \
    >"$root/ops/ansible/roles/r/defaults/main.yml"
  cat >"$root/ops/ansible/roles/r/templates/docker-compose.yml.j2" <<'T'
services:
  a:
    image: "{{ r_image }}"
{% if r_service_profile | bool %}
{{ 'a' | container_service_profile }}
{% endif %}
    deploy:
      resources:
        limits:
          memory: "{{ r_memory_limit }}"
{% if r_service_profile | bool %}
{{ 'a' | container_service_profile_pids(r_service_profile_pids_limit) }}
{% endif %}
T
}

scan() {
  CHECK_ROOT="$root" run "${BASH_UNDER_TEST:-/bin/bash}" -u "$SUBJECT"
}

@test "self-test passes" {
  run "${BASH_UNDER_TEST:-/bin/bash}" -u "$SUBJECT" --self-test
  [ "$status" -eq 0 ]
  [[ "$output" == *"OK: self-test"* ]]
}

@test "a template service that calls both filters, with a defaults entry, passes" {
  scan
  [ "$status" -eq 0 ]
  [[ "$output" == *"1 with a profile"* ]]
}

@test "a service that names no profile is refused with file and line" {
  printf 'services:\n  web:\n    image: x\n' >"$root/ops/compose/x/docker-compose.yml"
  scan
  [ "$status" -eq 1 ]
  [[ "$output" == *"ops/compose/x/docker-compose.yml:2: service 'web'"* ]]
}

@test "a plain file missing one setting is refused, naming the setting" {
  cat >"$root/ops/compose/x/docker-compose.yml" <<'T'
services:
  web:
    image: x
    cap_drop: ["ALL"]
    security_opt: ["no-new-privileges:true"]
    tmpfs: ["/tmp"]
    deploy:
      resources:
        limits:
          memory: 64M
          pids: 128
T
  scan
  [ "$status" -eq 1 ]
  [[ "$output" == *"lacks read_only: true"* ]]
}

@test "a .yml file holding Jinja is held to the template rule" {
  printf 'services:\n  web:\n    image: "{{ img }}"\n    cap_drop: ["ALL"]\n' >"$root/ops/compose/x/docker-compose.yml"
  scan
  [ "$status" -eq 1 ]
  [[ "$output" == *"service 'web' names no profile"* ]]
}

@test "a service missing from the role's pids map is refused" {
  printf 'r_service_profile: false\nr_service_profile_pids_limit:\n  b: 128\n' \
    >"$root/ops/ansible/roles/r/defaults/main.yml"
  scan
  [ "$status" -eq 1 ]
  [[ "$output" == *"has no entry for 'a'"* ]]
}

@test "a role whose switch defaults to true is refused" {
  printf 'r_service_profile: true\nr_service_profile_pids_limit:\n  a: 128\n' \
    >"$root/ops/ansible/roles/r/defaults/main.yml"
  scan
  [ "$status" -eq 1 ]
  [[ "$output" == *"do not set r_service_profile: false"* ]]
}

@test "a flow-style pids map is read" {
  printf 'r_service_profile: false\nr_service_profile_pids_limit: {a: 128}\n' \
    >"$root/ops/ansible/roles/r/defaults/main.yml"
  scan
  [ "$status" -eq 0 ]
}

@test "a service-level pids_limit is refused" {
  f="$root/ops/ansible/roles/r/templates/docker-compose.yml.j2"
  awk '{ print } /^    image: / { print "    pids_limit: 128" }' "$f" >"$f.new" && mv "$f.new" "$f"
  scan
  [ "$status" -eq 1 ]
  [[ "$output" == *"service-level pids_limit"* ]]
}

@test "the two filters called with different service names are refused" {
  sed -i.bak "s/{{ 'a' | container_service_profile_pids/{{ 'b' | container_service_profile_pids/" \
    "$root/ops/ansible/roles/r/templates/docker-compose.yml.j2"
  scan
  [ "$status" -eq 1 ]
  [[ "$output" == *"two service names"* ]]
}

@test "a listed file passes; a listed file now converted fails until its line is deleted" {
  printf 'services:\n  web:\n    image: x\n' >"$root/ops/compose/x/docker-compose.yml"
  echo "ops/compose/x/docker-compose.yml   # not converted" >"$root/ops/ci/compose-security-profile.allow"
  scan
  [ "$status" -eq 0 ]
  echo "ops/ansible/roles/r/templates/docker-compose.yml.j2" >>"$root/ops/ci/compose-security-profile.allow"
  scan
  [ "$status" -eq 1 ]
  [[ "$output" == *"compose-security-profile.allow:2"*"delete its line"* ]]
}

@test "a listed file that does not exist fails" {
  echo "ops/compose/gone/docker-compose.yml" >"$root/ops/ci/compose-security-profile.allow"
  scan
  [ "$status" -eq 1 ]
  [[ "$output" == *"does not exist"* ]]
}

@test "test fixtures are not scanned" {
  mkdir -p "$root/ops/ansible/roles/r/tests"
  printf 'services:\n  t:\n    image: x\n' >"$root/ops/ansible/roles/r/tests/docker-compose.yml"
  scan
  [ "$status" -eq 0 ]
}

@test "this repository passes" {
  run "${BASH_UNDER_TEST:-/bin/bash}" -u "$SUBJECT"
  [ "$status" -eq 0 ]
}
