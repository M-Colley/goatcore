#!/usr/bin/env bats
# door-proxy.sh, the ProxyCommand of a host behind an env door, reopens a door
# whose port-forward died mid-run, so the next connection lands instead of the
# run failing with "Connection to UNKNOWN port 65535 timed out".
#
# The fake door: a stub env-door.sh whose child (named session-manager-plugin,
# as the real one is) listens on the door port and speaks an SSH identification
# line on each connection. Killing that child is the forward dying. Each real
# open appends a line to $FIXTURE/opens. The ssh stub lands at once for
# door-open.sh's check and, given -W, makes the hop: it prints the first line
# that comes back through the door, so the proxy's stdout shows the banner only
# when the connection went through a live forward.

setup() {
  FIXTURE="$(mktemp -d)"
  mkdir -p "$FIXTURE/ops/scripts" "$FIXTURE/bin" "$FIXTURE/tmp"
  cp "$BATS_TEST_DIRNAME/../ops/scripts/door-open.sh" "$BATS_TEST_DIRNAME/../ops/scripts/door-proxy.sh" "$FIXTURE/ops/scripts/"
  PORT=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')
  export PORT FIXTURE
  ln -s "$(command -v python3)" "$FIXTURE/bin/session-manager-plugin"
  cat > "$FIXTURE/ops/scripts/env-door.sh" <<'SH'
#!/usr/bin/env bash
if [ "${2:-}" = --print ]; then
  echo "# door: $1 -> $(cat "$FIXTURE/target" 2>/dev/null || echo door-target) via local port $PORT"
  echo "#   ssh -p $PORT tester@127.0.0.1"
  exit 0
fi
echo open >> "$FIXTURE/opens"
sleep "${OPEN_DELAY:-0}"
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
        held.append(c)
    else:
        c.sendall(b"SSH-2.0-OpenSSH_stub\r\n"); c.close()
' "$PORT" "$silent" &
echo $! > "$FIXTURE/listener.pid"
wait
SH
  chmod +x "$FIXTURE/ops/scripts/env-door.sh"
  cat > "$FIXTURE/bin/ssh" <<'SH'
#!/usr/bin/env bash
case " $* " in
  *"/etc/hostname"*) echo asked >> "$FIXTURE/asked"; cat "$FIXTURE/lands-on" 2>/dev/null || echo door-target; exit 0 ;;
  *" -W "*) exec python3 -c '
import socket, sys
c = socket.create_connection(("127.0.0.1", int(sys.argv[1])), timeout=5)
sys.stdout.write(c.makefile().readline())' "$PORT" ;;
esac
exit 0
SH
  chmod +x "$FIXTURE/bin/ssh"
  export PATH="$FIXTURE/bin:$PATH" TMPDIR="$FIXTURE/tmp" DOOR_BANNER_TIMEOUT=2
  unset AWS_VAULT GOAT_AWS_PROFILE OPEN_DELAY
}

teardown() {
  pkill -KILL -f "$FIXTURE/ops/scripts/" 2>/dev/null
  [ -f "$FIXTURE/listener.pid" ] && kill -KILL "$(cat "$FIXTURE/listener.pid")" 2>/dev/null
  pkill -KILL -f "$FIXTURE/bin/session-manager-plugin" 2>/dev/null
  rm -rf "$FIXTURE"
}

proxy() { "$FIXTURE/ops/scripts/door-proxy.sh" zagros "$PORT" tester 100.127.0.9 22 3>&-; }
opens() { wc -l < "$FIXTURE/opens" 2>/dev/null | tr -d ' ' || echo 0; }
kill_forward() {
  local l; l=$(cat "$FIXTURE/listener.pid")
  kill -KILL "$l"
  for _ in 1 2 3 4 5 6 7 8 9 10; do nc -z 127.0.0.1 "$PORT" 2>/dev/null || return 0; sleep 0.5; done
  return 1
}

open_door() {
  run "$FIXTURE/ops/scripts/door-open.sh" zagros 3>&-
  [ "$status" -eq 0 ]
  for _ in 1 2 3 4 5 6 7 8 9 10; do nc -z 127.0.0.1 "$PORT" 2>/dev/null && break; sleep 0.5; done
}

@test "a live door: the connection goes straight through and nothing is reopened" {
  open_door
  listener=$(cat "$FIXTURE/listener.pid")
  run proxy
  [ "$status" -eq 0 ]
  [[ "$output" == "SSH-2.0-OpenSSH_stub"* ]]
  [[ "$output" != *"reopening"* ]]
  [ "$(cat "$FIXTURE/listener.pid")" = "$listener" ]
  [ "$(opens)" = 1 ]
}

@test "the hop through the door ends itself when the door stops passing data" {
  open_door
  printf '#!/usr/bin/env bash\ncase " $* " in *" -W "*) echo "$*" > "$FIXTURE/hop" ;; esac\n' > "$FIXTURE/bin/ssh"
  run proxy
  [ "$status" -eq 0 ]
  grep -q -- '-o ServerAliveInterval=15 -o ServerAliveCountMax=4 .*-W 100.127.0.9:22' "$FIXTURE/hop"
}

@test "the forward dies mid-run: the next connection reopens the door and lands, inside an aws-vault subshell too" {
  export AWS_VAULT=zagros-test
  open_door
  run proxy
  [[ "$output" == "SSH-2.0-OpenSSH_stub"* ]]
  first=$(cat "$FIXTURE/listener.pid")

  kill_forward

  run proxy
  [ "$status" -eq 0 ]
  [[ "$output" == *"door-proxy: door zagros (127.0.0.1:$PORT) is not answering as its target; reopening it with door-open.sh"* ]]
  [[ "$output" == *"SSH-2.0-OpenSSH_stub"* ]]
  [ "$(cat "$FIXTURE/listener.pid")" != "$first" ]
  [ "$(opens)" = 2 ]
  # The connection after that uses the reopened door as is.
  run proxy
  [ "$status" -eq 0 ]
  [[ "$output" != *"reopening"* ]]
  [ "$(opens)" = 2 ]
}

@test "a forward that holds its port and passes nothing is replaced" {
  open_door
  kill_forward
  # The door comes back silent, as a forward whose far end is gone does.
  echo 1 > "$FIXTURE/silent-sessions"
  set -m
  nohup "$FIXTURE/ops/scripts/env-door.sh" zagros >/dev/null 2>&1 3>&- &
  echo $! > "$FIXTURE/tmp/goat-doors/zagros.pid"
  set +m
  for _ in 1 2 3 4 5 6 7 8 9 10; do nc -z 127.0.0.1 "$PORT" 2>/dev/null && break; sleep 0.5; done
  silent_listener=$(cat "$FIXTURE/listener.pid")

  run proxy
  [ "$status" -eq 0 ]
  [[ "$output" == *"reopening it with door-open.sh"* ]]
  [[ "$output" == *"SSH-2.0-OpenSSH_stub"* ]]
  ! kill -0 "$silent_listener" 2>/dev/null
}

@test "a silent door: the reopen starts within ssh's ConnectTimeout and finishes after ssh gives up" {
  open_door
  kill_forward
  echo 1 > "$FIXTURE/silent-sessions"
  set -m
  nohup "$FIXTURE/ops/scripts/env-door.sh" zagros >/dev/null 2>&1 3>&- &
  echo $! > "$FIXTURE/tmp/goat-doors/zagros.pid"
  set +m
  for _ in 1 2 3 4 5 6 7 8 9 10; do nc -z 127.0.0.1 "$PORT" 2>/dev/null && break; sleep 0.5; done
  [ "$(opens)" = 2 ]
  # the script itself: HUP to a backgrounded proxy() reaches only its subshell
  "$FIXTURE/ops/scripts/door-proxy.sh" zagros "$PORT" tester 100.127.0.9 22 3>&- > "$FIXTURE/out.first" 2>&1 &
  first=$!
  # The first 5 s read of the silent door is over; a second read in this script
  # would still be running. ssh's ConnectTimeout is 10 s (ansible.cfg).
  sleep 7
  kill -KILL "$first"   # in place of ssh's HUP; see the case below
  wait "$first" || true
  for _ in $(seq 1 60); do [ ! -d "$FIXTURE/tmp/goat-doors/zagros.reopen.lock" ] && [ "$(opens)" = 3 ] && break; sleep 0.5; done
  [ "$(opens)" = 3 ]
  run proxy
  [ "$status" -eq 0 ]
  [[ "$output" == *"SSH-2.0-OpenSSH_stub"* ]]
  [[ "$output" != *"reopening"* ]]
}

@test "many connections at once share one reopen" {
  open_door
  kill_forward
  for i in 1 2 3 4 5; do proxy > "$FIXTURE/out.$i" 2>&1 & done
  wait
  for i in 1 2 3 4 5; do grep -q "SSH-2.0-OpenSSH_stub" "$FIXTURE/out.$i"; done
  [ "$(opens)" = 2 ]
}

@test "the reopen finishes when the ssh that started it gives up first; the retry lands" {
  open_door
  kill_forward
  export OPEN_DELAY=3
  # the script itself: HUP to a backgrounded proxy() reaches only its subshell
  "$FIXTURE/ops/scripts/door-proxy.sh" zagros "$PORT" tester 100.127.0.9 22 3>&- > "$FIXTURE/out.first" 2>&1 &
  first=$!
  sleep 1
  # ssh sends HUP to its ProxyCommand at ConnectTimeout. KILL stands in for it: a
  # runner that starts jobs with HUP ignored passes that on, and bash cannot
  # reset it, so a HUP here would stop nothing.
  kill -KILL "$first"
  wait "$first" || true
  run proxy
  [ "$status" -eq 0 ]
  [[ "$output" == *"SSH-2.0-OpenSSH_stub"* ]]
  [ "$(opens)" = 2 ]
}

@test "a door that will not reopen fails the connection with 255, the code ssh retries on" {
  open_door
  kill_forward
  printf '#!/bin/sh\nexit 1\n' > "$FIXTURE/ops/scripts/door-open.sh"
  run proxy
  [ "$status" -eq 255 ]
  [[ "$output" == *"door-proxy: door zagros did not reopen"* ]]
}

@test "a live door to another host is not used: the connection fails and the port is left alone" {
  nohup "$FIXTURE/ops/scripts/env-door.sh" other >/dev/null 2>&1 3>&- &
  for _ in 1 2 3 4 5 6 7 8 9 10; do nc -z 127.0.0.1 "$PORT" 2>/dev/null && break; sleep 0.5; done
  echo other-host > "$FIXTURE/lands-on"
  run proxy
  [ "$status" -eq 255 ]
  [[ "$output" != *"SSH-2.0-OpenSSH_stub"* ]]
  nc -z 127.0.0.1 "$PORT"
}

@test "a door opened elsewhere is asked for its host's name once, not on every connection" {
  command -v lsof >/dev/null || skip "lsof not installed"
  nohup "$FIXTURE/ops/scripts/env-door.sh" zagros >/dev/null 2>&1 3>&- &
  for _ in 1 2 3 4 5 6 7 8 9 10; do nc -z 127.0.0.1 "$PORT" 2>/dev/null && break; sleep 0.5; done
  run proxy; [ "$status" -eq 0 ]
  run proxy; [ "$status" -eq 0 ]
  [ "$(wc -l < "$FIXTURE/asked" | tr -d ' ')" = 1 ]
}

@test "the registry names another target for a live door: the recorded one is not used" {
  open_door
  run proxy
  [ "$status" -eq 0 ]
  first=$(cat "$FIXTURE/listener.pid")
  echo new-target > "$FIXTURE/target"; echo new-target > "$FIXTURE/lands-on"
  : > "$FIXTURE/asked"
  run proxy
  [ "$status" -eq 0 ]
  [ -s "$FIXTURE/asked" ]   # asked again, for the new target
  echo old-target > "$FIXTURE/lands-on"; echo third-target > "$FIXTURE/target"
  run proxy
  [ "$status" -ne 0 ]
}
