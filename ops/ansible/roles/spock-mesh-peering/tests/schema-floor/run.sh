#!/usr/bin/env bash
# The schema floor refuses to wire a database while any site is below the
# floor the play names, here version 8 for portal_registry
# (tasks/schema-floor.yml). Localhost only, with a stand-in
# docker; each case's own exit code is checked.
set -u
cd "$(dirname "$0")" || exit 1
export PATH="$PWD/bin:$PATH" ANSIBLE_LOCALHOST_WARNING=False ANSIBLE_INVENTORY_UNPARSED_WARNING=False
fail=0
logs=$(mktemp -d)
trap 'rm -rf "$logs"' EXIT
case_() { # case_ <name> <want rc 0|nonzero> <db> <here> <peer>
  local rc
  FAKE_SCHEMA_pg_here="$4" FAKE_SCHEMA_pg_peer="$5" \
    ansible-playbook -i inventory.ini playbook.yml -e "floor_db=$3" > "$logs/$1.log" 2>&1
  rc=$?
  if { [[ "$2" == 0 ]] && [[ "$rc" == 0 ]]; } || { [[ "$2" != 0 ]] && [[ "$rc" != 0 ]]; }; then
    echo "  ok   $1 (rc $rc)"
  else
    echo "  FAIL $1 (rc $rc, want $2)"; sed -n '1,200p' "$logs/$1.log"; fail=1
  fi
}
case_ both-at-floor        0       portal_registry 8 8
case_ both-above-floor     0       portal_registry 9 10
case_ peer-below-floor     nonzero portal_registry 8 7
case_ here-below-floor     nonzero portal_registry 7 8
case_ peer-unreadable      nonzero portal_registry 8 missing
case_ no-floor-for-the-db  0       netbird         missing missing

# The role's own floor for the portal registry names one of its migrations,
# so a goatnet whose sites all run the current portal is never refused.
migrations=../../../../../goat-zenoh-portal/internal/registry/migrations
floor=$(python3 -c 'import sys, yaml; print(yaml.safe_load(open(sys.argv[1]))["spock_mesh_schema_floor"]["portal_registry"])' ../../defaults/main.yml)
if ls "$migrations/$(printf '%04d' "$floor")_"*.sql >/dev/null 2>&1; then
  echo "  ok   the role's portal_registry floor $floor is a migration"
else
  echo "  FAIL the role's portal_registry floor $floor is no migration in $migrations"; fail=1
fi
exit "$fail"
