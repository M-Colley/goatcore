#!/usr/bin/env bash
# The schema floor refuses to wire a database while any site is below the
# floor the play names, here version 8 for the portal registry, 9 for the
# console's onboarding store and 5 for its org registry (tasks/schema-floors.yml,
# tasks/schema-floor.yml). The floor is keyed by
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
# case_ <name> <want rc 0|nonzero> <flag true|false> <db> <here> <peer> <want read: none|<db>:<schema>[+...]>
#       [<floors JSON>] [FAKE_SCHEMA_<container>__<schema>=<version> ...]
# The read is every store's database and schema the floor check read, in the
# order first read.
case_() {
  local rc floors="${8:-}"
  local -a own=("${@:9}")
  : > "$logs/$1.calls"
  local -a extra=()
  [[ -n "$floors" ]] && extra=(-e "{\"floors\": $floors}")
  env FAKE_LOG="$logs/$1.calls" FAKE_SCHEMA_pg_here="$5" FAKE_SCHEMA_pg_peer="$6" "${own[@]}" \
    ansible-playbook -i inventory.ini playbook.yml -e "floor_db=$4" -e "admin_stores_shared_database=$3" "${extra[@]}" \
    > "$logs/$1.log" 2>&1
  rc=$?
  local got=none
  if [[ -s "$logs/$1.calls" ]]; then
    got="$(awk 'p == "-d" { d = $0 }
      /^COPY .*schema_migrations/ { s = $2; sub(/\.schema_migrations$/, "", s); k = d ":" s; if (!(k in seen)) { seen[k] = 1; out = out (out == "" ? "" : "+") k } }
      { p = $0 } END { print out }' "$logs/$1.calls")"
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

# The console's onboarding store (id_console_onboard): its own database and
# public while the flag is false, schema id_console_onboard of goat_admin while
# it is true.
c='{"id_console_onboard": 9}'
case_ console-at-floor        0       false id_console_onboard 9 9    id_console_onboard:public "$c"
case_ console-peer-below      nonzero false id_console_onboard 9 8    id_console_onboard:public "$c"
case_ console-here-below      nonzero false id_console_onboard 8 9    id_console_onboard:public "$c"
case_ console-shared-at-floor 0       true  goat_admin         9 9    goat_admin:id_console_onboard "$c"
case_ console-shared-below    nonzero true  goat_admin         9 8    goat_admin:id_console_onboard "$c"
case_ console-old-db-no-floor 0       true  id_console_onboard missing missing none "$c"
# Both stores in goat_admin: each is held to its own floor, so the portal at
# its floor does not carry a console below its own.
b='{"portal_registry": 26, "id_console_onboard": 9}'
case_ shared-both-at-floor    0       true  goat_admin missing missing goat_admin:portal_registry+goat_admin:id_console_onboard "$b" \
  FAKE_SCHEMA_pg_here__portal_registry=26 FAKE_SCHEMA_pg_peer__portal_registry=26 \
  FAKE_SCHEMA_pg_here__id_console_onboard=9 FAKE_SCHEMA_pg_peer__id_console_onboard=9
case_ shared-console-peer-below nonzero true goat_admin missing missing goat_admin:portal_registry+goat_admin:id_console_onboard "$b" \
  FAKE_SCHEMA_pg_here__portal_registry=26 FAKE_SCHEMA_pg_peer__portal_registry=26 \
  FAKE_SCHEMA_pg_here__id_console_onboard=9 FAKE_SCHEMA_pg_peer__id_console_onboard=8

# The console's org registry (id_console_orgs): its own database and public
# while the flag is false, schema id_console_orgs of goat_admin while it is true.
o='{"id_console_orgs": 5}'
case_ orgs-at-floor           0       false id_console_orgs 5 5       id_console_orgs:public "$o"
case_ orgs-peer-below         nonzero false id_console_orgs 5 4       id_console_orgs:public "$o"
case_ orgs-here-below         nonzero false id_console_orgs 4 5       id_console_orgs:public "$o"
case_ orgs-shared-at-floor    0       true  goat_admin      5 5       goat_admin:id_console_orgs "$o"
case_ orgs-shared-below       nonzero true  goat_admin      5 4       goat_admin:id_console_orgs "$o"
case_ orgs-old-db-no-floor    0       true  id_console_orgs missing missing none "$o"
# The three stores in goat_admin: the org registry below its floor is refused
# while the other two are at theirs.
t='{"portal_registry": 26, "id_console_onboard": 9, "id_console_orgs": 5}'
case_ shared-three-orgs-peer-below nonzero true goat_admin missing missing \
  goat_admin:portal_registry+goat_admin:id_console_onboard+goat_admin:id_console_orgs "$t" \
  FAKE_SCHEMA_pg_here__portal_registry=26 FAKE_SCHEMA_pg_peer__portal_registry=26 \
  FAKE_SCHEMA_pg_here__id_console_onboard=9 FAKE_SCHEMA_pg_peer__id_console_onboard=9 \
  FAKE_SCHEMA_pg_here__id_console_orgs=5 FAKE_SCHEMA_pg_peer__id_console_orgs=4
case_ shared-three-at-floor   0       true  goat_admin missing missing \
  goat_admin:portal_registry+goat_admin:id_console_onboard+goat_admin:id_console_orgs "$t" \
  FAKE_SCHEMA_pg_here__portal_registry=26 FAKE_SCHEMA_pg_peer__portal_registry=26 \
  FAKE_SCHEMA_pg_here__id_console_onboard=9 FAKE_SCHEMA_pg_peer__id_console_onboard=9 \
  FAKE_SCHEMA_pg_here__id_console_orgs=5 FAKE_SCHEMA_pg_peer__id_console_orgs=5

# The role's own floor for the portal registry names one of its migrations,
# so a goatnet whose sites all run the current portal is never refused.
migrations=../../../../../goat-zenoh-portal/internal/registry/migrations
floor=$(python3 -c 'import sys, yaml; print(yaml.safe_load(open(sys.argv[1]))["spock_mesh_schema_floor"]["portal_registry"])' ../../defaults/main.yml)
if ls "$migrations/$(printf '%04d' "$floor")_"*.sql >/dev/null 2>&1; then
  echo "  ok   the role's portal_registry floor $floor is a migration"
else
  echo "  FAIL the role's portal_registry floor $floor is no migration in $migrations"; fail=1
fi

# The role's own floor for the console's onboarding store names a version in
# that store's Migrations list (Go, no .sql files).
store_go=../../../../../goat-id-console/internal/onboardstore/store.go
floor=$(python3 -c 'import sys, yaml; print(yaml.safe_load(open(sys.argv[1]))["spock_mesh_schema_floor"]["id_console_onboard"])' ../../defaults/main.yml)
if awk '/^var Migrations = /{m=1} m && /^}/{m=0} m' "$store_go" | grep -q "{Version: $floor,"; then
  echo "  ok   the role's id_console_onboard floor $floor is a migration"
else
  echo "  FAIL the role's id_console_onboard floor $floor is no version in the Migrations list of $store_go"; fail=1
fi

# The same for the org registry, whose Migrations list is one line.
store_go=../../../../../goat-id-console/internal/orgstore/store.go
floor=$(python3 -c 'import sys, yaml; print(yaml.safe_load(open(sys.argv[1]))["spock_mesh_schema_floor"]["id_console_orgs"])' ../../defaults/main.yml)
if grep -E '^var Migrations = ' "$store_go" | grep -q "{Version: $floor,"; then
  echo "  ok   the role's id_console_orgs floor $floor is a migration"
else
  echo "  FAIL the role's id_console_orgs floor $floor is no version in the Migrations list of $store_go"; fail=1
fi
exit "$fail"
