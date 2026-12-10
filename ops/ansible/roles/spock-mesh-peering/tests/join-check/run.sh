#!/usr/bin/env bash
# The join check (tasks/join-check.yml; ADR 1205 D9, ADR 1309, ADR 1311): which site
# reads the hub's authorization for which node, and when the step refuses.
# Localhost only, with a stand-in docker. Each case checks its exit code (a
# refusal must name GB-646) and the authorization reads made, "<container>
# <nodes>" joined by "+", or "none".
# What goat_hub_authorized answers after an admit_site, a sever_site or a
# restore_site is proved against the real ledger by
# ops/postgres/spock/tests/hub-authority/admit.sh; here a container's
# FAKE_AUTH lists the nodes it answers true for.
set -u
cd "$(dirname "$0")" || exit 1
export PATH="$PWD/bin:$PATH" ANSIBLE_LOCALHOST_WARNING=False ANSIBLE_INVENTORY_UNPARSED_WARNING=False \
  ANSIBLE_ROLES_PATH="$PWD/../../.."
fail=0
logs=$(mktemp -d)
trap 'rm -rf "$logs"' EXIT
# case_ <name> <want rc 0|nonzero> <hub> <want reads> [FAKE_*=... ...]
case_() {
  local rc got
  : > "$logs/$1.calls"
  env FAKE_LOG="$logs/$1.calls" "${@:5}" \
    ansible-playbook -i inventory.ini playbook.yml -e "goatnet_hub_site=$3" > "$logs/$1.log" 2>&1
  rc=$?
  got="$(paste -sd+ "$logs/$1.calls")"; got="${got:-none}"
  if { { [[ "$2" == 0 ]] && [[ "$rc" == 0 ]]; } || { [[ "$2" != 0 ]] && [[ "$rc" != 0 ]] && grep -q GB-646 "$logs/$1.log"; }; } \
     && [[ "$got" == "$4" ]]; then
    echo "  ok   $1 (rc $rc, reads $got)"
  else
    echo "  FAIL $1 (rc $rc, want $2; reads $got, want $4)"; sed -n '1,200p' "$logs/$1.log"; fail=1
  fi
}
# A site joins the hub: it has no subscription yet, so its own subscription
# from the hub is not checked; the hub, which has subscriptions, checks it.
case_ join-hub-not-admitted       nonzero site_peer "pg-peer site_here" \
  FAKE_SUBS_pg_here='0|site_peer' FAKE_SUBS_pg_peer='1|f'
case_ join-hub-admitted           0       site_peer "pg-peer site_here" \
  FAKE_SUBS_pg_here='0|site_peer' FAKE_SUBS_pg_peer='1|f' FAKE_AUTH_pg_peer=site_here
# A severed site, rebuilt and re-seeded, returns the same way: until the hub's
# restore_site is applied there, the hub answers false.
case_ severed-not-restored        nonzero site_peer "pg-peer site_here" \
  FAKE_SUBS_pg_here='0|site_peer' FAKE_SUBS_pg_peer='3|f'
case_ severed-restored            0       site_peer "pg-peer site_here" \
  FAKE_SUBS_pg_here='0|site_peer' FAKE_SUBS_pg_peer='3|f' FAKE_AUTH_pg_peer=site_here
# The founder is the hub with no peer yet (ADR 1311): the first join is not
# checked at either end; its own operator runs the founder-side mirror.
case_ hub-founder-first-peer      0       site_here none \
  FAKE_SUBS_pg_here='0|site_peer' FAKE_SUBS_pg_peer='0|f'
case_ first-join-into-hub         0       site_peer none \
  FAKE_SUBS_pg_here='0|site_peer' FAKE_SUBS_pg_peer='0|f'
# Once the hub has a peer it checks every later site, at both ends.
case_ hub-with-peers-refuses      nonzero site_here "pg-here site_peer" \
  FAKE_SUBS_pg_here='1|site_peer' FAKE_SUBS_pg_peer='0|f'
case_ hub-with-peers-admitted     0       site_here "pg-here site_peer" \
  FAKE_SUBS_pg_here='1|site_peer' FAKE_SUBS_pg_peer='0|f' FAKE_AUTH_pg_here=site_peer
# A site that belongs (it has subscriptions) and is not the hub checks a
# joiner before it subscribes to it.
case_ member-checks-joiner        nonzero site_hub  "pg-here site_peer" \
  FAKE_SUBS_pg_here='2|site_peer' FAKE_SUBS_pg_peer='0|f'
case_ member-joiner-admitted      0       site_hub  "pg-here site_peer" \
  FAKE_SUBS_pg_here='2|site_peer' FAKE_SUBS_pg_peer='0|f' FAKE_AUTH_pg_here=site_peer
# A joiner's peer that belongs checks the joiner before it subscribes to it.
case_ joiner-at-member-refused    nonzero site_hub  "pg-peer site_here" \
  FAKE_SUBS_pg_here='0|site_peer' FAKE_SUBS_pg_peer='2|f'
# A subscription from the hub's node is never checked.
case_ from-hub-not-checked        0       site_peer none \
  FAKE_SUBS_pg_here='2|site_peer' FAKE_SUBS_pg_peer='2|t'
# Subscriptions that exist are never checked again, at either end.
case_ both-sides-exist            0       site_hub  none \
  FAKE_SUBS_pg_here='2|' FAKE_SUBS_pg_peer='2|t'
# The hub's own subscriptions out to a site it has authorized pass.
case_ hub-to-admitted-member      0       site_here "pg-here site_peer" \
  FAKE_SUBS_pg_here='2|site_peer' FAKE_SUBS_pg_peer='2|t' FAKE_AUTH_pg_here=site_peer
# A goatnet that names no hub has nothing to admit with (ADR 1205 D1): no
# check is made, by a member or at a peer with subscriptions.
case_ no-hub-second-join          0       ""        none \
  FAKE_SUBS_pg_here='0|site_peer' FAKE_SUBS_pg_peer='1|f'
case_ no-hub-member-adds-peer     0       ""        none \
  FAKE_SUBS_pg_here='1|site_peer' FAKE_SUBS_pg_peer='0|f'
exit "$fail"
