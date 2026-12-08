#!/usr/bin/env bats
# door-open.sh --close stops the whole door, not only the pid it recorded.
#
# The real door is env-door.sh, which execs with-aws, aws ssm start-session and
# session-manager-plugin; the plugin is the process listening on the local
# port. Background processes close fd 3, which bats waits on. The stub
# listeners accept and close each probe, or the probes fill the accept queue
# and later ones stall.
# The stub env-door.sh here does the same in miniature: its child holds
# the port while the parent waits on it. ssh is a stub that always lands.

setup() {
  FIXTURE="$(mktemp -d)"
  mkdir -p "$FIXTURE/ops/scripts" "$FIXTURE/bin" "$FIXTURE/tmp"
  cp "$BATS_TEST_DIRNAME/../ops/scripts/door-open.sh" "$FIXTURE/ops/scripts/door-open.sh"
  PORT=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')
  export PORT FIXTURE
  # A listener whose process name is session-manager-plugin, as the real one is.
  ln -s "$(command -v python3)" "$FIXTURE/bin/session-manager-plugin"
  cat > "$FIXTURE/ops/scripts/env-door.sh" <<'SH'
#!/usr/bin/env bash
if [ "${2:-}" = --print ]; then
  echo "# door: $1 -> door-target via local port $PORT"
  echo "#   ssh -p $PORT tester@127.0.0.1"
  exit 0
fi
"$FIXTURE/bin/session-manager-plugin" -c '
import socket, sys
s = socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
s.bind(("127.0.0.1", int(sys.argv[1]))); s.listen(16)
while True: s.accept()[0].close()
' "$PORT" &
echo $! > "$FIXTURE/listener.pid"
wait
SH
  chmod +x "$FIXTURE/ops/scripts/env-door.sh"
  printf '#!/bin/sh\nexit 0\n' > "$FIXTURE/bin/ssh"
  chmod +x "$FIXTURE/bin/ssh"
  export PATH="$FIXTURE/bin:$PATH" TMPDIR="$FIXTURE/tmp"
  unset AWS_VAULT GOAT_AWS_PROFILE
}

teardown() {
  [ -f "$FIXTURE/listener.pid" ] && kill -KILL "$(cat "$FIXTURE/listener.pid")" 2>/dev/null
  [ -f "$FIXTURE/other.pid" ] && kill -KILL "$(cat "$FIXTURE/other.pid")" 2>/dev/null
  pkill -KILL -f "$FIXTURE/ops/scripts/env-door.sh" 2>/dev/null
  rm -rf "$FIXTURE"
}

listening() { nc -z 127.0.0.1 "$PORT" >/dev/null 2>&1; }
alive() { kill -0 "$1" 2>/dev/null; }

@test "--close stops the process holding the port, not only the recorded pid" {
  run "$FIXTURE/ops/scripts/door-open.sh" zagros 3>&-
  [ "$status" -eq 0 ]
  # The ssh stub lands at once, before the stub listener has bound the port.
  for _ in 1 2 3 4 5 6 7 8 9 10; do listening && break; sleep 1; done
  listening
  listener=$(cat "$FIXTURE/listener.pid")
  alive "$listener"

  run "$FIXTURE/ops/scripts/door-open.sh" zagros --close 3>&-
  [ "$status" -eq 0 ]
  [[ "$output" == *"port $PORT free"* ]]
  ! alive "$listener"
  ! listening
  [ ! -f "$FIXTURE/tmp/goat-doors/zagros.pid" ]
}

@test "--close stops a session-manager-plugin left by a door opened without its own process group" {
  # How a door was started before: backgrounded with job control off, so the
  # recorded pid leads no process group of its own.
  mkdir -p "$FIXTURE/tmp/goat-doors"
  nohup "$FIXTURE/ops/scripts/env-door.sh" zagros >/dev/null 2>&1 3>&- &
  echo $! > "$FIXTURE/tmp/goat-doors/zagros.pid"
  for _ in 1 2 3 4 5 6 7 8 9 10; do listening && break; sleep 1; done
  listening
  listener=$(cat "$FIXTURE/listener.pid")

  run "$FIXTURE/ops/scripts/door-open.sh" zagros --close 3>&-
  [ "$status" -eq 0 ]
  ! alive "$listener"
  ! listening
}

@test "--close leaves a listener that is not a door alone and says so" {
  python3 -c '
import socket, sys
s = socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
s.bind(("127.0.0.1", int(sys.argv[1]))); s.listen(16)
while True: s.accept()[0].close()
' "$PORT" 3>&- &
  echo $! > "$FIXTURE/other.pid"
  for _ in 1 2 3 4 5 6 7 8 9 10; do listening && break; sleep 1; done
  mkdir -p "$FIXTURE/tmp/goat-doors"
  sleep 300 3>&- &
  echo $! > "$FIXTURE/tmp/goat-doors/zagros.pid"

  run "$FIXTURE/ops/scripts/door-open.sh" zagros --close 3>&-
  [ "$status" -eq 1 ]
  [[ "$output" == *"still listening after close"* ]]
  alive "$(cat "$FIXTURE/other.pid")"
}
