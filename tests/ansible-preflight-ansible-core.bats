#!/usr/bin/env bats
# SPDX-License-Identifier: Apache-2.0
#
# ansible-preflight.sh refuses to start a play on an ansible-core older than
# ops/ansible/ansible-core-min.txt, or on one whose release it cannot read
# (GB-694). The gate is loaded out of the real script so the test cannot drift.

setup() {
  REPO_ROOT="$(cd "$BATS_TEST_DIRNAME/.." && pwd)"
  SCRIPT="$REPO_ROOT/ops/scripts/ansible-preflight.sh"
  GATE="$BATS_TEST_TMPDIR/gate.sh"
  sed -n '/^goat_ansible_core_gate() {/,/^}/p; /^goat_exec_ansible() {/,/^}/p' "$SCRIPT" > "$GATE"
  grep -q '^goat_ansible_core_gate() {' "$GATE"
  grep -q '^goat_exec_ansible() {' "$GATE"
  BIN="$BATS_TEST_TMPDIR/bin"
  mkdir -p "$BIN"
}

# start <first line of --version>: the script's own start of a play, with an
# ansible-playbook that prints that line, after a warning on stderr.
start() {
  printf '%s\n' "$1" > "$BIN/first-line"
  cat > "$BIN/ansible-playbook" <<'SH'
#!/bin/sh
if [ "$1" = --version ]; then
  echo "[WARNING]: a warning first" >&2
  cat "$(dirname "$0")/first-line"
  echo "  python version = 3.12.3 (main) [GCC]"
  exit 0
fi
echo "play started: $*"
SH
  chmod +x "$BIN/ansible-playbook"
  start_on "$BIN:$PATH"
}

start_on() {
  run env PATH="$1" REPO_ROOT="${TREE:-$REPO_ROOT}" ONE_ROLE="" \
    "${BASH_UNDER_TEST:-/bin/bash}" -c 'set -euo pipefail; . "$1"; goat_exec_ansible site.yml' _ "$GATE"
}

@test "releases older than the minimum are refused, in the form each one prints" {
  # Ubuntu 20.04, Ubuntu 22.04, Debian 12 and Ubuntu 24.04 packages, then pip.
  for v in "ansible-playbook 2.9.6" "ansible-playbook 2.10.8" "ansible-playbook [core 2.14.18]" \
           "ansible-playbook [core 2.16.3]" "ansible-playbook [core 2.18.20]"; do
    start "$v"
    echo "$v -> $status: $output"
    [ "$status" -eq 1 ]
    [[ "$output" == *"GB-694 REFUSE"*"$v is too old"*"2.19"* ]]
    [[ "$output" != *"play started"* ]]
  done
}

@test "the minimum and newer releases start the play" {
  for v in "2.19.0" "2.19.0rc1" "2.20.11" "3.0.0"; do
    start "ansible-playbook [core $v]"
    echo "$v -> $status: $output"
    [ "$status" -eq 0 ]
    [[ "$output" == *"play started: site.yml"* ]]
  done
}

@test "a release that cannot be read is refused and shown" {
  for v in "" "ansible-playbook" "ansible-playbook [core devel]" "a wrapper 2.20.11"; do
    start "$v"
    echo "$v -> $status: $output"
    [ "$status" -eq 1 ]
    [[ "$output" == *"GB-694 REFUSE"*"no release can be read"*"${v:-it printed nothing}"* ]]
    [[ "$output" != *"play started"* ]]
  done
}

@test "no ansible-playbook on PATH is refused" {
  for t in env cat sed; do ln -s "$(command -v "$t")" "$BIN/$t"; done
  start_on "$BIN"
  echo "$output"
  [ "$status" -eq 1 ]
  [[ "$output" == *"GB-694 REFUSE"* ]]
}

@test "a tree whose minimum is missing is refused" {
  TREE="$BATS_TEST_TMPDIR/no-tree" start "ansible-playbook [core 2.20.11]"
  [ "$status" -eq 1 ]
  [[ "$output" == *"GB-694 REFUSE"*"ansible-core-min.txt"* ]]
  [[ "$output" != *"play started"* ]]
}
