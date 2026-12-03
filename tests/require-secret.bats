#!/usr/bin/env bats
# ops/scripts/require-secret.sh: a step's secret is there to use, resolved, and,
# when the caller names a minimum, at least that long. The value is never printed.

REPO_ROOT="$(cd "$BATS_TEST_DIRNAME/.." && pwd)"
REQ="$REPO_ROOT/ops/scripts/require-secret.sh"

setup() {
  unset GOAT_SECRET_REF_PREFIX
}

@test "a value passes" {
  run env SOME_SECRET=abc "$REQ" GB-999 SOME_SECRET "the test"
  [ "$status" -eq 0 ]
}

@test "an unset value is refused with the code" {
  run env -u SOME_SECRET "$REQ" GB-999 SOME_SECRET "the test"
  [ "$status" -eq 1 ]
  [[ "$output" == "GB-999: SOME_SECRET is not set"* ]]
}

@test "a store reference is refused" {
  for ref in op://v/i/f bao://x bw://y; do
    run env SOME_SECRET="$ref" "$REQ" GB-999 SOME_SECRET "the test"
    [ "$status" -eq 1 ]
    [[ "$output" == "GB-999: SOME_SECRET still holds a secret store's reference"* ]]
  done
}

@test "a value shorter than the minimum is refused, without printing it" {
  run env SOME_SECRET=short-value "$REQ" GB-999 SOME_SECRET "the test" 32
  [ "$status" -eq 1 ]
  [[ "$output" == "GB-999: SOME_SECRET holds 11 characters"* ]]
  [[ "$output" == *"at least 32"* ]]
  [[ "$output" != *short-value* ]]
}

@test "a value of the minimum length passes" {
  run env SOME_SECRET="$(printf 'x%.0s' $(seq 1 32))" "$REQ" GB-999 SOME_SECRET "the test" 32
  [ "$status" -eq 0 ]
}

@test "a minimum that is not a number is a usage error" {
  run env SOME_SECRET=abc "$REQ" GB-999 SOME_SECRET "the test" many
  [ "$status" -eq 64 ]
}
