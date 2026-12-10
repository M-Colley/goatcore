#!/usr/bin/env bash
# The warning before the Spock wiring (ops/ansible/spock-peers-answer.yml) on the same
# three-site inventory as tests/unreachable-peer: site-c, a documentation
# address, does not answer. The play names site-c on a goatbuilder-warning
# line, does not name site-b (which answers) or this host, and passes: a peer
# that is down is a warning, never a stop.
set -u
cd "$(dirname "$0")" || exit 1
command -v ansible-playbook >/dev/null || { echo "SKIP: no ansible-playbook"; exit 0; }
export ANSIBLE_ROLES_PATH="$PWD/../../.." \
  ANSIBLE_LOCALHOST_WARNING=False ANSIBLE_INVENTORY_UNPARSED_WARNING=False ANSIBLE_HOST_KEY_CHECKING=False
PLAY="$PWD/../../../../spock-peers-answer.yml"
INV="$PWD/../unreachable-peer/inventory.ini"
LOG="$(mktemp)"
trap 'rm -f "$LOG"' EXIT
fail=0
check() { # check <name> <want> <got>
  if [[ "$3" == "$2" ]]; then echo "  ok   $1"; else echo "  FAIL $1: got [$3], want [$2]"; fail=1; fi
}
has() { grep -q -- "$1" "$LOG" && echo yes || echo no; }

[ -f "$PLAY" ] || { echo "  FAIL the play exists: $PLAY"; echo "FAILED"; exit 1; }
ansible-playbook -i "$INV" "$PLAY" -e target=site-a >"$LOG" 2>&1
rc=$?
check "a peer that does not answer leaves the play passing" 0 "$rc"
check "and is named on a goatbuilder-warning line" yes "$(has 'goatbuilder-warning: spock peer site-c did not answer over SSH')"
check "the peer that answers is not named" no "$(has 'goatbuilder-warning: spock peer site-b ')"
check "this host is not a peer of itself" no "$(has 'goatbuilder-warning: spock peer site-a ')"
[ "$rc" = 0 ] || tail -30 "$LOG"

[ "$fail" = 0 ] && echo "PASS" || echo "FAILED"
exit "$fail"
