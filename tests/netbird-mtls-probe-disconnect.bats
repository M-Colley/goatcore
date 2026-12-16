#!/usr/bin/env bats
# The stream part's disconnect check in ops/netbird/tests/traefik-mtls-probe.sh,
# run through its --peer-log-check mode against a stub docker on PATH. A
# disconnect line followed by more log than a pipe buffer holds is the case a
# grep -m1 on a pipe misses under pipefail: grep stops, docker logs dies of
# SIGPIPE and the pipeline fails. The stub exits with cat's status, as docker
# logs does when SIGPIPE kills it.

REPO_ROOT="$(cd "$BATS_TEST_DIRNAME/.." && pwd)"
PROBE="$REPO_ROOT/ops/netbird/tests/traefik-mtls-probe.sh"

setup() {
  mkdir -p "$BATS_TEST_TMPDIR/bin"
  cat > "$BATS_TEST_TMPDIR/bin/docker" <<'EOF'
#!/usr/bin/env bash
[ "$1" = logs ] || exit 99
cat "$STUB_LOG" || exit $?
exit "${STUB_RC:-0}"
EOF
  chmod +x "$BATS_TEST_TMPDIR/bin/docker"
  export PATH="$BATS_TEST_TMPDIR/bin:$PATH"
  export STUB_LOG="$BATS_TEST_TMPDIR/peer.log"
  seq 1 200000 > "$BATS_TEST_TMPDIR/bulk.log"
  cp "$BATS_TEST_TMPDIR/bulk.log" "$STUB_LOG"
}

# log_with <line>: the line, then 200000 more log lines.
log_with() {
  { echo "$1"; cat "$BATS_TEST_TMPDIR/bulk.log"; } > "$STUB_LOG"
}

@test "disconnect check: a disconnect followed by 200000 log lines fails the check" {
  log_with "WARN client: disconnected from management"
  run bash "$PROBE" --peer-log-check peer-a
  [ "$status" -eq 1 ]
  [[ "$output" == *"FAIL  stream: peer peer-a logged a management disconnect: WARN client: disconnected from management"* ]]
}

@test "disconnect check: a Job stream disconnect fails the check" {
  log_with "ERRO job stream disconnected, retrying"
  run bash "$PROBE" --peer-log-check peer-a
  [ "$status" -eq 1 ]
  [[ "$output" == *"FAIL  stream: peer peer-a logged a management disconnect: ERRO job stream disconnected"* ]]
}

@test "disconnect check: a disconnect as the last log line fails the check" {
  echo "WARN client: disconnected from management" >> "$STUB_LOG"
  run bash "$PROBE" --peer-log-check peer-a
  [ "$status" -eq 1 ]
  [[ "$output" == *"FAIL  stream: peer peer-a logged a management disconnect"* ]]
}

@test "disconnect check: a log with no disconnect line passes" {
  run bash "$PROBE" --peer-log-check peer-a
  [ "$status" -eq 0 ]
  [[ "$output" == *"PASS  stream: peer peer-a logged no management or Job stream disconnect"* ]]
}

@test "disconnect check: a log that cannot be read fails the check" {
  echo "Error: No such container: peer-a" > "$STUB_LOG"
  export STUB_RC=1
  run bash "$PROBE" --peer-log-check peer-a
  [ "$status" -eq 1 ]
  [[ "$output" == *"FAIL  stream: peer peer-a's log could not be read: Error: No such container: peer-a"* ]]
}

@test "disconnect check: each named container is checked" {
  run bash "$PROBE" --peer-log-check peer-a peer-b
  [ "$status" -eq 0 ]
  [[ "$output" == *"PASS  stream: peer peer-a logged"* ]]
  [[ "$output" == *"PASS  stream: peer peer-b logged"* ]]
}

@test "management log check: a log that cannot be read fails the check" {
  echo "Error: No such container: mgmt" > "$STUB_LOG"
  export STUB_RC=1
  run bash "$PROBE" --mgmt-log-check mgmt
  [ "$status" -eq 1 ]
  [[ "$output" == *"FAIL  management log could not be read: Error: No such container: mgmt"* ]]
}

@test "management log check: a panic in a log whose read then fails still fails the check" {
  log_with "panic: runtime error: invalid memory address"
  export STUB_RC=1
  run bash "$PROBE" --mgmt-log-check mgmt
  [ "$status" -eq 1 ]
  [[ "$output" == *"FAIL  management log could not be read"* ]]
}

@test "management log check: a FIPS refusal fails the check" {
  log_with "ERRO crypto/tls: use of X25519 is not allowed in FIPS 140-only mode"
  run bash "$PROBE" --mgmt-log-check mgmt
  [ "$status" -eq 1 ]
  [[ "$output" == *"FAIL  management log names a FIPS refusal or a panic: ERRO crypto/tls: use of X25519 is not allowed in FIPS"* ]]
}

@test "management log check: a clean log passes" {
  run bash "$PROBE" --mgmt-log-check mgmt
  [ "$status" -eq 0 ]
  [[ "$output" == *"PASS  management log has no FIPS refusal and no panic"* ]]
}
