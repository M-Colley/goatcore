#!/usr/bin/env bash
# tasks/core-ca.yml: a CA only added to our CA file (a CA rotation's announce) is written
# without restarting the republisher, which reads the file at its next dial; a first
# placement, a removal or a replacement restarts it.
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
LOG="$T/play.log"; FAILS=0
pass() { echo "  PASS  $1"; }
fail() { echo "  FAIL  $1"; FAILS=$((FAILS + 1)); }
pem() { local n; for n in "$@"; do printf -- '-----BEGIN CERTIFICATE-----\nQ0Et%s\n-----END CERTIFICATE-----\n' "$n"; done; }
src() { pem "$@" > "$T/src.pem"; }
restarts() { [ -f "$T/restarts" ] && wc -l < "$T/restarts" | tr -d ' ' || echo 0; }
play() {
  : > "$T/restarts"
  ANSIBLE_LOCALHOST_WARNING=false ansible-playbook -i localhost, "$HERE/core-ca.yml" \
    -e goat_fed_republisher_core_ca_src="$T/src.pem" -e goat_fed_republisher_dir="$T/dir" \
    -e goat_fed_republisher_ca_owner="$(id -un)" -e restart_log="$T/restarts" > "$LOG" 2>&1
}
mkdir -p "$T/dir"
echo "goat-fed-republisher test-core-ca"

src old
if play && [ "$(restarts)" = 1 ] && [ "$(cat "$T/dir/core-ca.pem")" = "$(pem old)" ]; then
  pass "first placement: written, one restart"
else
  fail "first placement: restarts=$(restarts)"; tail -15 "$LOG"
fi
if play && [ "$(restarts)" = 0 ]; then
  pass "unchanged: no restart"
else
  fail "unchanged: restarts=$(restarts)"; tail -15 "$LOG"
fi
src old next
if play && [ "$(restarts)" = 0 ] && [ "$(cat "$T/dir/core-ca.pem")" = "$(pem old next)" ] && grep -q "only adds" "$LOG"; then
  pass "a CA added and nothing removed: written, no restart, said why"
else
  fail "trust add: restarts=$(restarts)"; tail -15 "$LOG"
fi
src next
if play && [ "$(restarts)" = 1 ] && [ "$(cat "$T/dir/core-ca.pem")" = "$(pem next)" ]; then
  pass "a CA removed: written, one restart"
else
  fail "trust removal: restarts=$(restarts)"; tail -15 "$LOG"
fi
src other
if play && [ "$(restarts)" = 1 ]; then
  pass "replaced by a different CA: one restart"
else
  fail "replacement: restarts=$(restarts)"; tail -15 "$LOG"
fi

# tasks/main.yml places our CA through this file, and its other copy no longer holds it.
if grep -q "include_tasks: core-ca.yml" "$HERE/../tasks/main.yml" && ! grep -q "dest: core-ca.pem" "$HERE/../tasks/main.yml"; then
  pass "tasks/main.yml places our CA through tasks/core-ca.yml alone"
else
  fail "tasks/main.yml does not place our CA through tasks/core-ca.yml alone"
fi

[ "$FAILS" = 0 ] || { echo "goat-fed-republisher test-core-ca: $FAILS failed"; exit 1; }
echo "goat-fed-republisher test-core-ca: ok"
