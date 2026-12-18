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
# The stub door speaks an SSH identification line on each connection, as an
# sshd behind a working door does. A door started while
# $FIXTURE/silent-sessions holds a count above zero is silent instead: it
# accepts and never speaks, as a door whose far end is gone does (the count
# drops by one per silent door started).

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
silent=0
n=$(cat "$FIXTURE/silent-sessions" 2>/dev/null || echo 0)
if [ "$n" -gt 0 ]; then silent=1; echo $((n - 1)) > "$FIXTURE/silent-sessions"; fi
"$FIXTURE/bin/session-manager-plugin" -c '
import socket, sys
s = socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
s.bind(("127.0.0.1", int(sys.argv[1]))); s.listen(16)
held = []
while True:
    c = s.accept()[0]
    if sys.argv[2] == "1":
        held.append(c)  # accepted, never spoken to
    else:
        c.sendall(b"SSH-2.0-OpenSSH_stub\r\n"); c.close()
' "$PORT" "$silent" &
echo $! > "$FIXTURE/listener.pid"
wait
SH
  chmod +x "$FIXTURE/ops/scripts/env-door.sh"
  # The host behind the door gives its name; $FIXTURE/lands-on names another one, and
  # with $FIXTURE/no-land ssh does not land at all.
  printf '#!/bin/sh\n[ ! -e "$FIXTURE/no-land" ] || exit 255\ncat "$FIXTURE/lands-on" 2>/dev/null || echo door-target\n' > "$FIXTURE/bin/ssh"
  chmod +x "$FIXTURE/bin/ssh"
  export PATH="$FIXTURE/bin:$PATH" TMPDIR="$FIXTURE/tmp" DOOR_BANNER_TIMEOUT=2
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

@test "a door that accepts and never speaks is closed and opened fresh once, then OPEN" {
  echo 1 > "$FIXTURE/silent-sessions"
  run "$FIXTURE/ops/scripts/door-open.sh" zagros 3>&-
  [ "$status" -eq 0 ]
  [[ "$output" == *"no SSH banner came through within 2s; closing that session and opening a fresh one"* ]]
  [[ "$output" == *"OPEN, ssh lands on door-target"* ]]
  [ "$(cat "$FIXTURE/silent-sessions")" = 0 ]
}

@test "a door silent twice is refused with GB-006 and left closed" {
  echo 2 > "$FIXTURE/silent-sessions"
  run "$FIXTURE/ops/scripts/door-open.sh" zagros 3>&-
  [ "$status" -eq 1 ]
  [[ "$output" == *"door-open: GB-006: door zagros did not open: port $PORT listens but no SSH banner came through within 2s, twice"* ]]
  [[ "$output" != *"OPEN"* ]]
  ! listening
  [ ! -f "$FIXTURE/tmp/goat-doors/zagros.pid" ]
}

@test "--status reports a listening door with no SSH banner as stale and opens nothing" {
  echo 1 > "$FIXTURE/silent-sessions"
  mkdir -p "$FIXTURE/tmp/goat-doors"
  nohup "$FIXTURE/ops/scripts/env-door.sh" zagros >/dev/null 2>&1 3>&- &
  echo $! > "$FIXTURE/tmp/goat-doors/zagros.pid"
  for _ in 1 2 3 4 5 6 7 8 9 10; do listening && break; sleep 1; done
  listener=$(cat "$FIXTURE/listener.pid")

  run "$FIXTURE/ops/scripts/door-open.sh" zagros --status 3>&-
  [ "$status" -eq 1 ]
  [[ "$output" == *"listening but no SSH banner within 2s"* ]]
  [ "$(cat "$FIXTURE/listener.pid")" = "$listener" ]
}

@test "--status reports OPEN with the banner a speaking door returns" {
  run "$FIXTURE/ops/scripts/door-open.sh" zagros 3>&-
  [ "$status" -eq 0 ]
  run "$FIXTURE/ops/scripts/door-open.sh" zagros --status 3>&-
  [ "$status" -eq 0 ]
  [[ "$output" == *"OPEN and landing on door-target"*"SSH-2.0-OpenSSH_stub"* ]]
}

@test "a door that lands on another host is replaced when this script opened it, then refused and closed" {
  run "$FIXTURE/ops/scripts/door-open.sh" zagros 3>&-
  [ "$status" -eq 0 ]
  for _ in 1 2 3 4 5 6 7 8 9 10; do listening && break; sleep 1; done
  echo other-host > "$FIXTURE/lands-on"
  run "$FIXTURE/ops/scripts/door-open.sh" zagros 3>&-
  [ "$status" -eq 1 ]
  [[ "$output" == *"stale session on $PORT, replacing it"* ]]
  [[ "$output" == *"a fresh door zagros lands on other-host, not on door-target; closing it"* ]]
  ! listening
  [ ! -f "$FIXTURE/tmp/goat-doors/zagros.confirmed" ]
}

@test "a port held by another door is left alone and refused, naming the host that answered" {
  nohup "$FIXTURE/ops/scripts/env-door.sh" other >/dev/null 2>&1 3>&- &
  for _ in 1 2 3 4 5 6 7 8 9 10; do listening && break; sleep 1; done
  echo other-host > "$FIXTURE/lands-on"
  run "$FIXTURE/ops/scripts/door-open.sh" zagros 3>&-
  [ "$status" -eq 1 ]
  [[ "$output" == *"port $PORT lands on other-host, not on door-target, and is held by a session this script did not open"* ]]
  listening
  run "$FIXTURE/ops/scripts/door-open.sh" zagros --status 3>&-
  [ "$status" -eq 1 ]
  [[ "$output" == *"lands on other-host, not on door-target"* ]]
}

@test "a port held by another door whose ssh does not land is left alone and refused" {
  nohup "$FIXTURE/ops/scripts/env-door.sh" other >/dev/null 2>&1 3>&- &
  for _ in 1 2 3 4 5 6 7 8 9 10; do listening && break; sleep 1; done
  other=$(cat "$FIXTURE/listener.pid")
  touch "$FIXTURE/no-land"
  # A stale pidfile of this script's own, for a door that is gone.
  mkdir -p "$FIXTURE/tmp/goat-doors"; sh -c 'exit 0' & gone=$!; wait "$gone"; echo "$gone" > "$FIXTURE/tmp/goat-doors/zagros.pid"
  run "$FIXTURE/ops/scripts/door-open.sh" zagros 3>&-
  [ "$status" -eq 1 ]
  [[ "$output" == *"port $PORT is held by a session this script did not open"* ]]
  # Refused before any attempt to replace it.
  [[ "$output" != *"stale session on $PORT"* ]]
  listening
  alive "$other"
}

# another <name>: a session this script did not start, on the same port.
another() {
  nohup "$FIXTURE/ops/scripts/env-door.sh" other >/dev/null 2>&1 3>&- &
  for _ in 1 2 3 4 5 6 7 8 9 10; do listening && break; sleep 1; done
  listening
}

@test "a listener this script did not start is left alone when its host gives no name, an old pid file included" {
  another
  : > "$FIXTURE/lands-on"
  mkdir -p "$FIXTURE/tmp/goat-doors"; echo 999999 > "$FIXTURE/tmp/goat-doors/zagros.pid"
  listener=$(cat "$FIXTURE/listener.pid")
  run "$FIXTURE/ops/scripts/door-open.sh" zagros 3>&-
  [ "$status" -eq 1 ]
  [[ "$output" == *"port $PORT is held by a session this script did not open"* ]]
  alive "$listener"
}

@test "another session takes the port while the door starts: it is left alone" {
  # This door never binds; the other session is there by the time the port answers.
  cp "$FIXTURE/ops/scripts/env-door.sh" "$FIXTURE/bin/real-door"
  cat > "$FIXTURE/ops/scripts/env-door.sh" <<'SH'
#!/usr/bin/env bash
[ "${2:-}" != --print ] || exec "$FIXTURE/bin/real-door" "$@"
: > "$FIXTURE/starting"; sleep 60
SH
  echo other-host > "$FIXTURE/lands-on"
  ( until [ -e "$FIXTURE/starting" ]; do sleep 0.1; done
    exec python3 -c 'import os, sys; os.setsid(); os.execv(sys.argv[1], sys.argv[1:])' "$FIXTURE/bin/real-door" other ) >/dev/null 2>&1 3>&- &
  run "$FIXTURE/ops/scripts/door-open.sh" zagros 3>&-
  [ "$status" -eq 1 ]
  [[ "$output" == *"held by a session this script did not open; it is left alone"* ]]
  alive "$(cat "$FIXTURE/listener.pid")"
  listening
}

@test "a door whose first process is gone is still this script's own, and is replaced" {
  run "$FIXTURE/ops/scripts/door-open.sh" zagros 3>&-
  [ "$status" -eq 0 ]
  for _ in 1 2 3 4 5 6 7 8 9 10; do listening && break; sleep 1; done
  first=$(cat "$FIXTURE/listener.pid")
  kill -KILL "$(cat "$FIXTURE/tmp/goat-doors/zagros.pid")"
  : > "$FIXTURE/lands-on"
  run "$FIXTURE/ops/scripts/door-open.sh" zagros 3>&-
  [[ "$output" == *"stale session on $PORT, replacing it"* ]]
  ! alive "$first"
}

@test "the listener changes while its name is asked: the new one is not recorded" {
  run "$FIXTURE/ops/scripts/door-open.sh" zagros 3>&-
  [ "$status" -eq 0 ]
  for _ in 1 2 3 4 5 6 7 8 9 10; do listening && break; sleep 1; done
  first=$(cat "$FIXTURE/listener.pid")
  # While ssh runs, that listener goes and another session takes the port.
  cat > "$FIXTURE/bin/ssh" <<'SH'
#!/usr/bin/env bash
kill -KILL "$(cat "$FIXTURE/listener.pid")"
nohup "$FIXTURE/ops/scripts/env-door.sh" other >/dev/null 2>&1 &
for _ in 1 2 3 4 5 6 7 8 9 10; do nc -z 127.0.0.1 "$PORT" >/dev/null 2>&1 && break; sleep 1; done
echo door-target
SH
  run "$FIXTURE/ops/scripts/door-open.sh" zagros 3>&-
  [ "$status" -eq 0 ]
  listening
  [ "$(cat "$FIXTURE/listener.pid")" != "$first" ]
  [ ! -e "$FIXTURE/tmp/goat-doors/zagros.confirmed" ]
}
