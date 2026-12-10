#!/usr/bin/env bash
# test-restart-owed.sh — with goat_zenoh_restart_owed on, a notified router restart
# does not run: the role writes the core's owed mark (its compose project), which the
# last play of peering-republisher.yml restarts together with the edge and the
# republisher. Off, the router restarts and its wait runs, as before, and no mark is
# written.
#
# Runs tests/restart-owed.yml (the role's handlers) on localhost with a stand-in docker
# and a stand-in REST endpoint:
#   - owed: no docker call, the mark names the compose project, the wait does not run;
#   - not owed: one `docker compose ... up -d --force-recreate`, the wait passes, no mark;
#   - owed over an existing mark: the mark is replaced, not appended to.
#
# Usage:  ops/ansible/roles/goat-zenoh/tests/test-restart-owed.sh
# Exit:   0 = pass (or SKIP when ansible-playbook or python3 is missing); 1 = fail.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
for tool in ansible-playbook python3; do
  if ! command -v "$tool" >/dev/null 2>&1; then
    echo "goat-zenoh test-restart-owed: SKIP ($tool not on PATH)"
    exit 0
  fi
done

T="$(mktemp -d)"
FAILS=0
pass() { echo "  PASS  $1"; }
fail() { echo "  FAIL  $1"; FAILS=$((FAILS + 1)); }

mkdir -p "$T/bin" "$T/www/@/local" "$T/opt/zagros-zenoh"
echo ok > "$T/www/@/local/router"
cat > "$T/bin/docker" <<'STUB'
#!/usr/bin/env bash
echo "docker $*" >> "$DOCKER_LOG"
STUB
chmod +x "$T/bin/docker"
PORT="$(python3 -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')"
python3 -m http.server "$PORT" --bind 127.0.0.1 --directory "$T/www" >/dev/null 2>&1 &
WEB=$!
trap 'kill "$WEB" 2>/dev/null || true; rm -rf "$T"' EXIT
for _ in 1 2 3 4 5 6 7 8 9 10; do
  python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:$PORT/@/local/router')" 2>/dev/null && break
  sleep 0.3
done

# run <owed true|false>: run the play; its output in $T/out.
run() {
  : > "$T/docker.log"
  PATH="$T/bin:$PATH" DOCKER_LOG="$T/docker.log" ANSIBLE_NOCOLOR=1 \
    ansible-playbook -i localhost, "$HERE/restart-owed.yml" \
    -e "goat_zenoh_restart_owed=$1" \
    -e "goat_zenoh_compose_path=$T/opt/zagros-zenoh/docker-compose.yml" \
    -e "goat_restart_owed_dir=$T/owed" -e "zenoh_stack=zagros-zenoh" \
    -e "goat_zenoh_rest_host=127.0.0.1" -e "goat_zenoh_rest_port=$PORT" \
    > "$T/out" 2>&1
}

echo "goat-zenoh: a router restart, run now or owed"

rm -rf "$T/owed"
if run true; then
  if [ ! -s "$T/docker.log" ]; then pass "owed: docker is not called"; else fail "owed: docker was called: $(cat "$T/docker.log")"; fi
  if [ "$(sed -n 1p "$T/owed/zagros-zenoh" 2>/dev/null)" = "$T/opt/zagros-zenoh" ]; then
    pass "owed: the mark names the router's compose project"
  else
    fail "owed: no mark naming $T/opt/zagros-zenoh in $T/owed ($(ls "$T/owed" 2>&1))"
  fi
  if grep -A1 'Wait for zenoh router after restart' "$T/out" | grep -q '^ok:'; then
    fail "owed: the wait for a restarted router ran"
  else
    pass "owed: the wait for a restarted router does not run"
  fi
else
  fail "owed: the play failed"; tail -20 "$T/out"
fi

rm -rf "$T/owed"
if run false; then
  if grep -q 'compose -f .*/opt/zagros-zenoh/docker-compose.yml up -d --force-recreate' "$T/docker.log" \
     && [ "$(wc -l < "$T/docker.log")" -eq 1 ]; then
    pass "not owed: the router is recreated once"
  else
    fail "not owed: want one recreate, docker saw: $(cat "$T/docker.log")"
  fi
  if [ ! -e "$T/owed/zagros-zenoh" ]; then pass "not owed: no mark is written"; else fail "not owed: a mark was written"; fi
  if grep -A1 'Wait for zenoh router after restart' "$T/out" | grep -q '^ok:'; then
    pass "not owed: the wait for the restarted router passes"
  else
    fail "not owed: the wait for the restarted router did not pass"
  fi
else
  fail "not owed: the play failed"; tail -20 "$T/out"
fi

mkdir -p "$T/owed"
printf 'stale\nstale-pending\n' > "$T/owed/zagros-zenoh"
if run true && [ "$(cat "$T/owed/zagros-zenoh")" = "$T/opt/zagros-zenoh" ]; then
  pass "owed over a mark: the mark is replaced"
else
  fail "owed over a mark: want only the project, got: $(cat "$T/owed/zagros-zenoh" 2>&1)"
fi

[ "$FAILS" = 0 ] || { echo "goat-zenoh test-restart-owed: $FAILS failed"; exit 1; }
echo "goat-zenoh test-restart-owed: all passed"
