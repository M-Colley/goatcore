#!/usr/bin/env bats
# ops/ci/check-no-catchall-subscription.sh: a passing and a failing fixture.

setup() {
  SCRIPT="$BATS_TEST_DIRNAME/../ops/ci/check-no-catchall-subscription.sh"
  D="$(mktemp -d)"
}

teardown() { rm -rf "$D"; }

@test "a catch-all subscribe key with a reason passes" {
  printf 'audit_subscriber_subscribe_key: "**"  # catch-all: the audit record of this site\n' >"$D/defaults.yml"
  run bash "$SCRIPT" "$D/defaults.yml"
  [ "$status" -eq 0 ]
  [[ "$output" == ok:* ]]
}

@test "a catch-all subscribe key without a reason fails and names the line" {
  printf 'x: 1\nbench_sub_keys: ["acme/**", "*/sensors/**"]\n' >"$D/defaults.yml"
  run bash "$SCRIPT" "$D/defaults.yml"
  [ "$status" -eq 1 ]
  [[ "$output" == *"defaults.yml:2:"* ]]
}

@test "a block list item, a compose environment item and a compose default are read" {
  printf 'x_subscribe_keys:\n  - "**"\nenvironment:\n  - ZENOH_SUBSCRIBE_KEY=**\n  ZENOH_WATCH_KEY: "${ZENOH_WATCH_KEY:-**}"\n' >"$D/compose.yml"
  run bash "$SCRIPT" "$D/compose.yml"
  [ "$status" -eq 1 ]
  [[ "$output" == *"compose.yml:2:"* && "$output" == *"compose.yml:4:"* && "$output" == *"compose.yml:5:"* ]]
}

@test "in an env file the reason goes on the comment line above" {
  printf '# catch-all: the audit record of this site\nZENOH_SUBSCRIBE_KEY=**\n' >"$D/x.env"
  run bash "$SCRIPT" "$D/x.env"
  [ "$status" -eq 0 ]
}

@test "an exact key and an access-rule key list pass" {
  printf 'presence_health_watch_key: "acme/presence/**"\ngoat_zenoh_router_peer_read_key_exprs: ["**"]\n' >"$D/defaults.yml"
  run bash "$SCRIPT" "$D/defaults.yml"
  [ "$status" -eq 0 ]
}

@test "the self-test passes" {
  run bash "$SCRIPT" --self-test
  [ "$status" -eq 0 ]
}

@test "a file named on the command line is read from the caller's directory, and a missing one is an error" {
  printf 'x_subscribe_key: "**"\n' >"$D/main.yml"
  run bash -c 'cd "$1" && bash "$2" main.yml' _ "$D" "$SCRIPT"
  [ "$status" -eq 1 ]
  run bash -c 'cd "$1" && bash "$2" not-there.yml' _ "$D" "$SCRIPT"
  [ "$status" -eq 2 ]
}
