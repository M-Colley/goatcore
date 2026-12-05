#!/usr/bin/env bash
# The schema floor refuses to wire a database while any site is below the
# floor the play names, here version 8 for the portal registry
# (tasks/schema-floors.yml, tasks/schema-floor.yml). The floor is keyed by
# store; the registry is the portal_registry database (schema public) while
# admin_stores_shared_database is false, and schema portal_registry of
# goat_admin while it is true (ADR 1296). Localhost only, with a stand-in
# docker; each case's own exit code is checked, and the database and schema the
# read named.
set -u
cd "$(dirname "$0")" || exit 1
export PATH="$PWD/bin:$PATH" ANSIBLE_LOCALHOST_WARNING=False ANSIBLE_INVENTORY_UNPARSED_WARNING=False \
  ANSIBLE_ROLES_PATH="$PWD/../../.."
fail=0
logs=$(mktemp -d)
trap 'rm -rf "$logs"' EXIT
case_() { # case_ <name> <want rc 0|nonzero> <flag true|false> <db> <here> <peer> <want read: none|<db>:<schema>>
  local rc
  : > "$logs/$1.calls"
  FAKE_LOG="$logs/$1.calls" FAKE_SCHEMA_pg_here="$5" FAKE_SCHEMA_pg_peer="$6" \
    ansible-playbook -i inventory.ini playbook.yml -e "floor_db=$4" -e "admin_stores_shared_database=$3" \
    > "$logs/$1.log" 2>&1
  rc=$?
  local got=none
  if [[ -s "$logs/$1.calls" ]]; then
    got="$(awk 'p == "-d" { d = $0 } /^COPY .*schema_migrations/ { s = $2; sub(/\.schema_migrations$/, "", s) } { p = $0 } END { print d ":" s }' "$logs/$1.calls")"
  fi
  if { { [[ "$2" == 0 ]] && [[ "$rc" == 0 ]]; } || { [[ "$2" != 0 ]] && [[ "$rc" != 0 ]]; }; } && [[ "$got" == "$7" ]]; then
    echo "  ok   $1 (rc $rc, read $got)"
  else
    echo "  FAIL $1 (rc $rc, want $2; read $got, want $7)"; sed -n '1,200p' "$logs/$1.log"; fail=1
  fi
}
# admin_stores_shared_database false: the registry's own database, schema public.
case_ both-at-floor           0       false portal_registry 8 8       portal_registry:public
case_ both-above-floor        0       false portal_registry 9 10      portal_registry:public
case_ peer-below-floor        nonzero false portal_registry 8 7       portal_registry:public
case_ here-below-floor        nonzero false portal_registry 7 8       portal_registry:public
case_ peer-unreadable         nonzero false portal_registry 8 missing portal_registry:public
case_ no-floor-for-the-db     0       false netbird         missing missing none
case_ shared-db-not-yet       0       false goat_admin      missing missing none
# admin_stores_shared_database true: goat_admin, schema portal_registry. The old
# database has no store in it, so no floor there.
case_ shared-at-floor         0       true  goat_admin      8 8       goat_admin:portal_registry
case_ shared-peer-below       nonzero true  goat_admin      8 7       goat_admin:portal_registry
case_ shared-peer-unreadable  nonzero true  goat_admin      8 missing goat_admin:portal_registry
case_ shared-old-db-no-floor  0       true  portal_registry missing missing none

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
