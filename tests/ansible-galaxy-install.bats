#!/usr/bin/env bats

# Tests for ops/ci/ansible-galaxy-install.sh, with a stand-in ansible-galaxy
# on PATH that records its calls.

REPO_ROOT="$(cd "$BATS_TEST_DIRNAME/.." && pwd)"
SUBJECT="$REPO_ROOT/ops/ci/ansible-galaxy-install.sh"

setup() {
  bin="$BATS_TEST_TMPDIR/bin"
  mkdir -p "$bin"
  export CALLS="$BATS_TEST_TMPDIR/calls" STATE="$BATS_TEST_TMPDIR/state"
  : >"$CALLS"
  echo 0 >"$STATE.install"
  echo 0 >"$STATE.verify"
  # INSTALL_HANG: the first install call hangs (an attempt cut off by its bound).
  # INSTALL_DELAY: seconds every install call takes (a slow runner).
  # VERIFY_FAILS: how many verify calls fail before one passes.
  cat >"$bin/ansible-galaxy" <<'SH'
#!/bin/sh
echo "$*" >>"$CALLS"
case "$2" in
install)
  n=$(cat "$STATE.install"); echo $((n + 1)) >"$STATE.install"
  if [ "$n" -eq 0 ] && [ -n "${INSTALL_HANG:-}" ]; then sleep 30; fi
  if [ -n "${INSTALL_DELAY:-}" ]; then sleep "$INSTALL_DELAY"; fi
  if [ -n "${INSTALL_FAILS_WITH:-}" ]; then printf '%s\n' "$INSTALL_FAILS_WITH"; exit "${INSTALL_RC:-250}"; fi
  echo "installed"
  ;;
verify)
  n=$(cat "$STATE.verify"); echo $((n + 1)) >"$STATE.verify"
  if [ "$n" -lt "${VERIFY_FAILS:-0}" ]; then echo "plugins/modules/modprobe.py is missing"; exit 1; fi
  echo "verified"
  ;;
esac
SH
  chmod 755 "$bin/ansible-galaxy"
  # Long enough that no attempt is cut off by a slow runner; the test of a cut
  # off attempt sets its own short bound.
  export PATH="$bin:$PATH" GALAXY_ATTEMPT_SECONDS=30
}

@test "a clean install is verified and passes" {
  run "${BASH_UNDER_TEST:-/bin/bash}" "$SUBJECT" -r requirements.yml
  [ "$status" -eq 0 ]
  [[ "$output" == *"every collection matches its manifest"* ]]
  [ "$(grep -c 'collection install' "$CALLS")" -eq 1 ]
  grep -q 'collection verify --offline -r requirements.yml' "$CALLS"
}

@test "a clean install on a slow runner is still one attempt" {
  INSTALL_DELAY=2 run "${BASH_UNDER_TEST:-/bin/bash}" "$SUBJECT" -r requirements.yml
  [ "$status" -eq 0 ]
  [ "$(grep -c 'collection install' "$CALLS")" -eq 1 ]
}

@test "an attempt cut off by its bound is followed by a forced install" {
  GALAXY_ATTEMPT_SECONDS=5 INSTALL_HANG=1 run "${BASH_UNDER_TEST:-/bin/bash}" "$SUBJECT" -r requirements.yml
  [ "$status" -eq 0 ]
  [ "$(sed -n 1p "$CALLS")" = "collection install --timeout 60 -r requirements.yml" ]
  [ "$(sed -n 2p "$CALLS")" = "collection install --timeout 60 --force-with-deps -r requirements.yml" ]
}

@test "an install that does not match its manifest is installed again, forced" {
  VERIFY_FAILS=1 run "${BASH_UNDER_TEST:-/bin/bash}" "$SUBJECT" -r requirements.yml
  [ "$status" -eq 0 ]
  [[ "$output" == *"does not match its manifest"* ]]
  grep -q -- '--force-with-deps' "$CALLS"
}

@test "an install that never verifies fails and says so" {
  VERIFY_FAILS=9 run "${BASH_UNDER_TEST:-/bin/bash}" "$SUBJECT" -r requirements.yml
  [ "$status" -eq 1 ]
  [[ "$output" == *"does not match its manifest (ansible-galaxy collection verify --offline"* ]]
}

@test "a Galaxy answer that is not its API counts as Galaxy, not the requirements file" {
  INSTALL_FAILS_WITH="KeyError: 'results'" run "${BASH_UNDER_TEST:-/bin/bash}" "$SUBJECT" -r requirements.yml
  [ "$status" -eq 69 ]
  [[ "$output" == *"environment: Ansible Galaxy did not answer after 3 attempts (last exit 250)"* ]]
  [ "$(grep -c 'collection install' "$CALLS")" -eq 3 ]
}

@test "an install error that names no network cause still fails with its own exit" {
  INSTALL_FAILS_WITH="ERROR! Failed to resolve the requested dependencies map" INSTALL_RC=1 run "${BASH_UNDER_TEST:-/bin/bash}" "$SUBJECT" -r requirements.yml
  [ "$status" -eq 1 ]
  [[ "$output" == *"failed (exit 1), not a network cause"* ]]
  [ "$(grep -c 'collection install' "$CALLS")" -eq 1 ]
}
