#!/usr/bin/env bash
# The forward-origins check on a site whose peer does not answer over SSH
# (site-c, a documentation address): the check reads the peers that answer,
# names the one it could not read on a goatbuilder-owed line and passes. It
# still refuses (GB-351) a subscription with forward_origins set on a peer
# that answers, and still fails when it cannot read this host itself. sort.yml
# gives the role's sorting a result that carries unreachable: false: it is read.
set -u
cd "$(dirname "$0")" || exit 1
command -v ansible-playbook >/dev/null || { echo "SKIP: no ansible-playbook"; exit 0; }
export PATH="$PWD/bin:$PATH" ANSIBLE_ROLES_PATH="$PWD/../../.." \
  ANSIBLE_LOCALHOST_WARNING=False ANSIBLE_INVENTORY_UNPARSED_WARNING=False ANSIBLE_HOST_KEY_CHECKING=False
LOG="$(mktemp)"
trap 'rm -f "$LOG"' EXIT
fail=0
check() { # check <name> <want> <got>
  if [[ "$3" == "$2" ]]; then echo "  ok   $1"; else echo "  FAIL $1: got [$3], want [$2]"; fail=1; fi
}
play() { ansible-playbook -i inventory.ini playbook.yml "$@" >"$LOG" 2>&1; echo $?; }
has() { grep -q -- "$1" "$LOG" && echo yes || echo no; }

rc="$(play)"
check "a peer that does not answer leaves the check passing" 0 "$rc"
check "and is named on a goatbuilder-owed line" yes "$(has 'goatbuilder-owed: spock-forward-origins site-c ')"
check "the peer that answers is not named" no "$(has 'goatbuilder-owed: spock-forward-origins site-b ')"
[ "$rc" = 0 ] || tail -30 "$LOG"

rc="$(FAKE_FORWARD_pg_b=1 play)"
check "forward_origins on a peer that answers is still refused" 2 "$rc"
check "with GB-351 naming it" yes "$(has 'GB-351 refusing to wire Spock: 1 subscription(s) with forward_origins set: site-b goat.sub_pg-b')"

rc="$(play -e target=site-c)"
check "this host not answering still fails the run" yes "$([ "$rc" != 0 ] && echo yes || echo no)"
check "and is never an owed line" no "$(has 'goatbuilder-owed: spock-forward-origins site-c ')"

ansible-playbook -i inventory.ini sort.yml >"$LOG" 2>&1
rc=$?
check "a result carrying unreachable: false is read, and its forward_origins refused" 2 "$rc"
check "with GB-351 naming it" yes "$(has 'GB-351 refusing to wire Spock: 1 subscription(s) with forward_origins set: site-b goat.sub_pg_b')"
check "and it is never named as owed" no "$(has 'goatbuilder-owed: spock-forward-origins site-b ')"
check "the result that is unreachable is named as owed" yes "$(has 'goatbuilder-owed: spock-forward-origins site-c ')"

[ "$fail" = 0 ] && echo "PASS" || echo "FAILED"
exit "$fail"
