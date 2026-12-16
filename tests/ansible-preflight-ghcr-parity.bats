#!/usr/bin/env bats
# SPDX-License-Identifier: Apache-2.0
#
# ansible-preflight.sh asks the registry-parity checker with the credential the
# hosts pull with (GHCR_READ_TOKEN) when it is set, runs the checker once per
# tree state, says "not verified" once, and refuses a gap on every run. The
# function is loaded out of the real script so the test cannot drift; the
# checker is a stub and nothing reaches a registry.

setup() {
  SCRIPT="$BATS_TEST_DIRNAME/../ops/scripts/ansible-preflight.sh"
  GUARD="$BATS_TEST_TMPDIR/guard.sh"
  {
    grep '^GOAT_PARITY_TTL_MIN=' "$SCRIPT"
    sed -n '/^goat_ghcr_parity_check() {/,/^}/p' "$SCRIPT"
  } > "$GUARD"
  grep -q '^goat_ghcr_parity_check() {' "$GUARD"
  R="$BATS_TEST_TMPDIR/repo"
  LOG="$BATS_TEST_TMPDIR/checker.log"
  mkdir -p "$R/ops/ci" "$R/ops/pins" "$R/ops/ansible/group_vars/zagros_hosts" "$BATS_TEST_TMPDIR/cache"
  printf 'app_image: "ghcr.io/{{ ghcr_org }}/app@sha256:aaaa"\n' > "$R/ops/ansible/group_vars/zagros_hosts/pins.yml"
  : > "$R/ops/pins/fleet-pins.yaml"
  : > "$LOG"
  # The stub records one line per call: whether the credential it was handed is
  # the expected one (never the credential itself), then answers $STUB_RC.
  cat > "$R/ops/ci/check-ghcr-namespace-parity.sh" <<'STUB'
#!/usr/bin/env bash
if [ "${GHCR_TOKEN:-}" = "${STUB_EXPECT:-}" ]; then echo "call credential=expected" >> "$STUB_LOG"
else echo "call credential=other" >> "$STUB_LOG"; fi
case "${STUB_RC:-0}" in
  1)  echo "FAIL: 1 pinned reference(s) do NOT resolve under $3." >&2 ;;
  75) echo "INDETERMINATE: 1 pinned reference(s) under $3 answered 401/403 to this credential." >&2 ;;
esac
exit "${STUB_RC:-0}"
STUB
  chmod +x "$R/ops/ci/check-ghcr-namespace-parity.sh"
}

# One preflight run of the tree. `set -euo pipefail` as in the real script.
run_check() {
  run env -i PATH="$PATH" HOME="$BATS_TEST_TMPDIR" XDG_CACHE_HOME="$BATS_TEST_TMPDIR/cache" \
    REPO_ROOT="$R" SCRIPT_DIR="$R/ops/scripts" GHCR_ORG=example-org STUB_LOG="$LOG" "$@" \
    bash -c 'set -euo pipefail; . "$1"; goat_ghcr_parity_check; echo passed' _ "$GUARD"
}

calls() { grep -c '^call' "$LOG" || true; }

@test "the check is called once, before the play starts" {
  run grep -c '^goat_ghcr_parity_check$' "$SCRIPT"
  [ "$output" = 1 ]
}

@test "with GHCR_READ_TOKEN set, the checker is asked with that credential" {
  run_check GHCR_READ_TOKEN=pull-credential GHCR_TOKEN=some-other-credential STUB_EXPECT=pull-credential
  [ "$status" -eq 0 ]
  [ "$(cat "$LOG")" = "call credential=expected" ]
  [[ "$output" != *pull-credential* ]]
}

@test "the token goatbuilder minted for the play comes before GHCR_READ_TOKEN" {
  run_check GOAT_REGISTRY_READ_TOKEN=minted-credential GHCR_READ_TOKEN=pull-credential STUB_EXPECT=minted-credential
  [ "$status" -eq 0 ]
  [ "$(cat "$LOG")" = "call credential=expected" ]
  [[ "$output" != *minted-credential* ]]
}

@test "without GHCR_READ_TOKEN, the checker keeps the credential it had" {
  run_check GHCR_TOKEN=some-other-credential STUB_EXPECT=some-other-credential
  [ "$status" -eq 0 ]
  [ "$(cat "$LOG")" = "call credential=expected" ]
}

@test "a verified tree is checked once across two runs, and again when a pin changes" {
  run_check; [ "$status" -eq 0 ]; [ -z "$output" ] || [ "$output" = passed ]
  run_check; [ "$status" -eq 0 ]
  [ "$(calls)" -eq 1 ]
  printf 'app_image: "ghcr.io/{{ ghcr_org }}/app@sha256:bbbb"\n' > "$R/ops/ansible/group_vars/zagros_hosts/pins.yml"
  run_check; [ "$status" -eq 0 ]
  [ "$(calls)" -eq 2 ]
}

@test "an INDETERMINATE result is printed once across two runs and never blocks" {
  run_check STUB_RC=75
  [ "$status" -eq 0 ]
  [[ "$output" == *"was NOT verified (rc=75, credential: gh auth token)"* ]]
  [[ "$output" == *"INDETERMINATE"* ]]
  [[ "$output" == *"Configure the registry App for goatbuilder"* ]]
  [[ "$output" == *passed* ]]
  run_check STUB_RC=75
  [ "$status" -eq 0 ]
  [ "$output" = passed ]
  [ "$(calls)" -eq 1 ]
}

@test "setting GHCR_READ_TOKEN after an INDETERMINATE result asks again" {
  run_check STUB_RC=75
  run_check STUB_RC=75 GHCR_READ_TOKEN=pull-credential STUB_EXPECT=pull-credential
  [ "$status" -eq 0 ]
  [[ "$output" == *"credential: GHCR_READ_TOKEN"* ]]
  [[ "$output" == *"the pull of that image on the host fails too"* ]]
  [ "$(calls)" -eq 2 ]
}

@test "a gap is refused on the first run and again on the second" {
  run_check STUB_RC=1
  [ "$status" -eq 3 ]
  [[ "$output" == *"ansible-preflight: REFUSE"* ]]
  [[ "$output" != *passed* ]]
  run_check STUB_RC=1
  [ "$status" -eq 3 ]
  [[ "$output" == *"FAIL: 1 pinned reference(s) do NOT resolve under example-org."* ]]
  [[ "$output" == *"ansible-preflight: REFUSE"* ]]
  [ "$(calls)" -eq 2 ]
}

@test "a gap is still refused after the same tree was recorded as verified" {
  run_check; [ "$status" -eq 0 ]
  printf 'app_image: "ghcr.io/{{ ghcr_org }}/app@sha256:cccc"\n' > "$R/ops/ansible/group_vars/zagros_hosts/pins.yml"
  run_check STUB_RC=1
  [ "$status" -eq 3 ]
}

@test "GOAT_SKIP_GHCR_PARITY=1 skips the check" {
  run_check GOAT_SKIP_GHCR_PARITY=1 STUB_RC=1
  [ "$status" -eq 0 ]
  [ "$(calls)" -eq 0 ]
}

@test "no writable cache directory: the check runs every time and still proceeds" {
  run_check XDG_CACHE_HOME=/dev/null/nope STUB_RC=75; [ "$status" -eq 0 ]
  run_check XDG_CACHE_HOME=/dev/null/nope STUB_RC=75; [ "$status" -eq 0 ]
  [[ "$output" == *"was NOT verified"* ]]
  [ "$(calls)" -eq 2 ]
}
