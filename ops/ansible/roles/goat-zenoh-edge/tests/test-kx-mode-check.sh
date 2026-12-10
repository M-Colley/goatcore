#!/usr/bin/env bash
# test-kx-mode-check.sh — the last play of peering-republisher.yml (tag
# peering-restart-together) imports tasks/kx-mode-check.yml without the role's
# defaults. It reads the edge's values from what `goat federate apply` rendered
# (fed_work, fed_edge_group), which name goat_zenoh_edge_partner_id but not
# goat_zenoh_edge_stack, so the check derives the stack name as the defaults do.
#
# Runs that play of the real peering-republisher.yml on localhost, a member of
# peering_edges and peering_cores, with goat_peering_restart_together on, an empty
# owed-restart folder, the inward-link check off, and a stand-in docker whose `logs`
# prints the boot markers the test sets:
#   - switch on, the edge's last boot says "only": the play passes and reads
#     `docker logs goat-zenoh-edge-<partner>`;
#   - switch on, the last boot says "preferred" (an earlier boot said "only"): the
#     play fails at the check;
#   - switch off in the rendered values: no `docker logs` call;
# and that peering-republisher.yml passes ansible-playbook --syntax-check.
#
# Usage:  ops/ansible/roles/goat-zenoh-edge/tests/test-kx-mode-check.sh
# Exit:   0 = pass (or SKIP when ansible-playbook is missing); 1 = fail.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
PLAY="$(cd "$HERE/../../.." && pwd)/peering-republisher.yml"
if ! command -v ansible-playbook >/dev/null 2>&1; then
  echo "goat-zenoh-edge test-kx-mode-check: SKIP (ansible-playbook not on PATH)"
  exit 0
fi

T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT
FAILS=0
pass() { echo "  PASS  $1"; }
fail() { echo "  FAIL  $1"; FAILS=$((FAILS + 1)); }

mkdir -p "$T/bin" "$T/owed" "$T/fed/applied/ops/ansible/group_vars/xab_edge"
cat > "$T/bin/docker" <<'STUB'
#!/usr/bin/env bash
# A stand-in docker: `logs` prints the boot markers in $DOCKER_LOGS.
echo "docker $*" >> "$DOCKER_LOG"
case "$1" in
  logs) cat "$DOCKER_LOGS" ;;
  *) exit 1 ;;
esac
STUB
chmod +x "$T/bin/docker"

cat > "$T/inventory.ini" <<'INV'
[peering_edges]
localhost ansible_connection=local ansible_python_interpreter=auto_silent

[peering_cores]
localhost
INV

ONLY='goat FIPS: AWS-LC FIPS module active; SecP256r1MLKEM768 only key exchange'
PREFERRED='goat FIPS: AWS-LC FIPS module active; SecP256r1MLKEM768 preferred key exchange'

# rendered <true|false>: the edge values `goat federate apply` writes, with the switch.
rendered() {
  printf 'goat_zenoh_edge_partner_id: "xab"\ngoat_zenoh_edge_kx_pq_only: %s\n' "$1" \
    > "$T/fed/applied/ops/ansible/group_vars/xab_edge/main.yml"
}

LOG="$T/play.log"
play() {
  : > "$T/docker.log"
  PATH="$T/bin:$PATH" DOCKER_LOG="$T/docker.log" DOCKER_LOGS="$T/logs" \
  ANSIBLE_NOCOLOR=1 ANSIBLE_RETRY_FILES_ENABLED=0 ANSIBLE_LOCALHOST_WARNING=0 \
    ansible-playbook -i "$T/inventory.ini" "$PLAY" --tags peering-restart-together \
    -e ansible_become=false -e goat_peering_restart_together=true \
    -e "goat_restart_owed_dir=$T/owed" -e goat_zenoh_edge_verify_inward_link=false \
    -e "fed_work=$T/fed" -e fed_edge_group=xab_edge > "$LOG" 2>&1
}

echo "goat-zenoh-edge test-kx-mode-check"

if ansible-playbook -i "$T/inventory.ini" "$PLAY" --syntax-check > "$LOG" 2>&1; then
  pass "peering-republisher.yml passes --syntax-check"
else
  fail "peering-republisher.yml --syntax-check"; tail -15 "$LOG"
fi

rendered true; printf '%s\n' "$ONLY" > "$T/logs"
if play && grep -qx 'docker logs goat-zenoh-edge-xab' "$T/docker.log"; then
  pass "switch on, the edge says only: the play passes, reading goat-zenoh-edge-xab"
else
  fail "switch on, only marker"; cat "$T/docker.log"; tail -15 "$LOG"
fi

rendered true; printf '%s\n%s\n' "$ONLY" "$PREFERRED" > "$T/logs"
if ! play && grep -qx 'docker logs goat-zenoh-edge-xab' "$T/docker.log" && grep -q 'FAILED' "$LOG"; then
  pass "switch on, the edge's last boot says preferred: the play fails at the check"
else
  fail "switch on, preferred marker"; tail -15 "$LOG"
fi

rendered false; printf '%s\n' "$PREFERRED" > "$T/logs"
if play && ! grep -q 'docker logs' "$T/docker.log"; then
  pass "switch off: no docker logs call"
else
  fail "switch off"; cat "$T/docker.log"; tail -15 "$LOG"
fi

if [ "$FAILS" -gt 0 ]; then
  echo "goat-zenoh-edge test-kx-mode-check: $FAILS FAIL"
  exit 1
fi
echo "goat-zenoh-edge test-kx-mode-check: PASS"
