#!/usr/bin/env bats

@test "ansible-preflight.sh redacts the argv in every bypass hint" {
  run bash ops/scripts/ansible-preflight-redaction-test.sh
  [ "$status" -eq 0 ]
}

@test "with-secrets and posture.py fail closed on an unpinned OP_ACCOUNT" {
  run bash ops/secrets/posture-op-account-test.sh
  [ "$status" -eq 0 ]
}
