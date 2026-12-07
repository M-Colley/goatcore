#!/usr/bin/env bash
# id-admin-console-store with admin_stores_shared_database (ADR 1296 D1, D4)
# against a real Postgres (a throwaway container), through the stand-in docker
# in bin/. It checks that:
#   - with the flag false, a new host gets the two store databases, the
#     console login's, and no shared database, and pg_hba admits the login to
#     the two;
#   - with the flag true on a new host: goat_admin is made for the bootstrap
#     role, PUBLIC may not connect, no old database is made, both schemas are
#     the login's, pg_hba admits the login to goat_admin, and the login makes
#     its tables in each schema through search_path, cannot create in the
#     database or in public, and cannot use the portal registry's schema; a
#     second, routine run changes nothing;
#   - with the flag true on a site whose stores still have tables in their own
#     databases, the role refuses with GB-593, naming drive.sh, and writes
#     nothing (no goat_admin);
#   - after ops/postgres/admin-stores-merge/merge.sh moved both stores, a
#     routine deploy (no superuser password) gives the schemas to the login,
#     the rows are read through search_path, the old databases are as merge.sh
#     left them, and a second run changes nothing;
#   - a table the console makes empty on every start (admin_invites) that the
#     old database has and goat_admin lacks does not stop the role, and the
#     login makes it in its schema; rows in a table goat_admin lacks do;
#   - goat_admin carrying the spock extension is refused (GB-538) unless
#     spock_mesh_databases names it, and then both schemas are made; a store's
#     own database carrying it stays refused, named or not;
#   - a site born with the flag true on a postgres-spock image whose first boot
#     still made the two old databases (empty, postgres's) and no goat_admin:
#     the role makes goat_admin and both schemas there, and leaves the old
#     databases as the first boot made them;
#   - a schema another role holds is refused.
set -u
cd "$(dirname "$0")" || exit 1
DOCKER="${DOCKER:-$(command -v docker)}" || { echo "SKIP: no docker"; exit 0; }  # DOCKER=podman for Podman
command -v ansible-playbook >/dev/null || { echo "SKIP: no ansible-playbook"; exit 0; }
WORK="$(mktemp -d)" || exit 1
PG="console-shared-test-$$"
MERGE="$(cd ../../../../../postgres/admin-stores-merge && pwd)/merge.sh"
export SHARED_TEST_DOCKER="$DOCKER" SHARED_TEST_PG="$PG"
export SHARED_TEST_IMAGE_LABELS='{"goat.id-console.store":"postgres"}'
export SHARED_TEST_MARKER="$WORK/STORE"
export PATH="$PWD/bin:$PATH" ANSIBLE_LOCALHOST_WARNING=False ANSIBLE_INVENTORY_UNPARSED_WARNING=False
ANSIBLE_ROLES_PATH="$(cd ../../.. && pwd)"; export ANSIBLE_ROLES_PATH
trap '"$DOCKER" rm -f "$PG" >/dev/null 2>&1; rm -rf "$WORK"' EXIT
"$DOCKER" run -d --name "$PG" -e POSTGRES_PASSWORD=console-shared-test "${SHARED_TEST_IMAGE:-postgres:16}" >/dev/null || exit 1
for _ in $(seq 60); do "$DOCKER" exec "$PG" pg_isready -h 127.0.0.1 -U postgres >/dev/null 2>&1 && break; sleep 1; done
sql() { # sql <database> <statement> [role] [search_path]
  "$DOCKER" exec -i ${4:+-e "PGOPTIONS=-c search_path=$4"} "$PG" psql -U "${3:-postgres}" -d "$1" -tAXq -v ON_ERROR_STOP=1 -c "$2" 2>&1
}
"$DOCKER" exec "$PG" psql -U postgres -qc "CREATE ROLE portal_registry_owner NOLOGIN" >/dev/null || exit 1

fail=0
check() { # check <name> <want> <got>
  if [[ "$3" == "$2" ]]; then echo "  ok   $1"; else echo "  FAIL $1: got [$3], want [$2]"; fail=1; fi
}
LOG="$WORK/play.log"
play() { ansible-playbook -i localhost, playbook.yml "$@" > "$LOG" 2>&1; }
ok_play() { play "$@" || { sed -n '1,200p' "$LOG"; fail=1; }; }
changed() { # the recap's count; the tasks that changed, when any did
  local c; c="$(grep -Eo 'changed=[0-9]+' "$LOG" | tail -1)"
  [[ "$c" == changed=0 ]] || c="$c ($(grep -B3 '^changed:' "$LOG" | grep '^TASK' | tr '\n' ' '))"
  echo "$c"
}
refused() { # refused <name> <text the failure names> <play args...>
  local name="$1" text="$2"; shift 2
  if play "$@"; then echo "  FAIL $name: the play passed"; fail=1
  elif grep -qF -- "$text" "$LOG"; then echo "  ok   $name"
  else echo "  FAIL $name: the play failed, but not naming [$text]"; sed -n '1,200p' "$LOG"; fail=1; fi
}
# The host is marked postgres throughout: the role writes a new host's marker
# as root, which this test does not run as. A deploy with the superuser
# password provisions the databases on a marked host as on a new one.
routine() { printf 'postgres\n' > "$SHARED_TEST_MARKER"; }
routine
exists() { sql postgres "SELECT count(*) FROM pg_database WHERE datname = '$1'"; }
owner_of() { sql postgres "SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = '$1'"; }
schema_owner() { sql "$1" "SELECT pg_get_userbyid(nspowner) FROM pg_namespace WHERE nspname = '$2'"; }
hba() { sql postgres "SELECT count(*) FROM pg_hba_file_rules WHERE '$1' = ANY(database) AND 'id_console' = ANY(user_name) AND error IS NULL"; }
on() { ON=(-e admin_stores_shared_database=true -e "admin_stores_database=$1"
             -e "id_admin_console_onboard_db_name=$2" -e "id_admin_console_org_db_name=$3"); }
SUPER=(-e postgres_superuser_password=console-shared-test)
fp() { # merge.sh's own fingerprint of an old store database
  local f
  f="$(DOCKER="$DOCKER" PG_CONTAINER="$PG" STATE_DIR="$WORK/merge-state" bash "$MERGE" "$1" "$1" --print-fingerprint 2>&1)" || { echo "no fingerprint: $f"; return; }
  printf '%s' "$f" | cksum
}

echo "the flag false on a new host: two databases, as before"
ok_play "${SUPER[@]}" -e admin_stores_database=goat_admin_off
check "the onboarding database is the login's" "id_console" "$(owner_of id_console_onboard)"
check "the org database is the login's" "id_console" "$(owner_of id_console_orgs)"
check "no shared database is made" "0" "$(exists goat_admin_off)"
check "pg_hba admits the login to the two" "1" "$(hba id_console_onboard)"

echo "the flag true on a new host"
on goat_admin new_onboard new_orgs; ok_play "${SUPER[@]}" "${ON[@]}"
check "goat_admin is made, the bootstrap role's" "postgres" "$(owner_of goat_admin)"
check "no old database is made" "0|0" "$(exists new_onboard)|$(exists new_orgs)"
check "PUBLIC may not connect" "false" "$(sql postgres "SELECT has_database_privilege('portal_registry_owner', 'goat_admin', 'CONNECT')::text")"
check "the onboarding schema is the login's" "id_console" "$(schema_owner goat_admin id_console_onboard)"
check "the org schema is the login's" "id_console" "$(schema_owner goat_admin id_console_orgs)"
check "pg_hba admits the login to goat_admin" "1" "$(hba goat_admin)"
check "the login makes its table through search_path" "id_console_orgs" \
  "$(sql goat_admin "CREATE TABLE schema_migrations (version int); SELECT table_schema FROM information_schema.tables WHERE table_name = 'schema_migrations'" id_console id_console_orgs)"
c="$(sql goat_admin 'CREATE SCHEMA mine' id_console)"
check "the login cannot create a schema" "denied" "$([[ "$c" == *"permission denied"* ]] && echo denied || echo "$c")"
c="$(sql goat_admin 'CREATE TABLE public.t (a int)' id_console)"
check "the login cannot create in public" "denied" "$([[ "$c" == *"permission denied"* ]] && echo denied || echo "$c")"
sql goat_admin "CREATE SCHEMA portal_registry AUTHORIZATION portal_registry_owner; CREATE TABLE portal_registry.slots (a int)" >/dev/null
c="$(sql goat_admin 'SELECT count(*) FROM portal_registry.slots' id_console)"
check "the login cannot read the portal registry's schema" "denied" "$([[ "$c" == *"permission denied"* ]] && echo denied || echo "$c")"
on goat_admin new_onboard new_orgs; ok_play "${ON[@]}"
check "a second, routine run changes nothing" "changed=0" "$(changed)"

echo "the flag true where the stores still have tables in their own databases (D4)"
ok_play "${SUPER[@]}" -e id_admin_console_onboard_db_name=old_onboard -e id_admin_console_org_db_name=old_orgs -e admin_stores_database=goat_admin_unused
sql old_onboard "CREATE TABLE schema_migrations (version int, applied_at bigint); INSERT INTO schema_migrations VALUES (1, 0);
                 CREATE TABLE invites (id bigserial PRIMARY KEY, who text); INSERT INTO invites (who) VALUES ('a'), ('b')" id_console >/dev/null
sql old_orgs "CREATE TABLE schema_migrations (version int, applied_at bigint); INSERT INTO schema_migrations VALUES (1, 0);
              CREATE TABLE orgs (id bigserial PRIMARY KEY, name text); INSERT INTO orgs (name) VALUES ('o')" id_console >/dev/null
routine
on goat_admin_m old_onboard old_orgs; refused "refused, naming drive.sh" "ops/postgres/admin-stores-merge/drive.sh" "${ON[@]}"
check "with GB-593" "yes" "$(grep -qF GB-593 "$LOG" && echo yes)"
check "nothing is written: no goat_admin_m" "0" "$(exists goat_admin_m)"

echo "after merge.sh moved both stores, a routine deploy"
OLD="$(fp old_onboard)$(fp old_orgs)"
for s in onboard orgs; do
  DOCKER="$DOCKER" PG_CONTAINER="$PG" STATE_DIR="$WORK/merge-state" bash "$MERGE" "old_$s" "id_console_$s" --target goat_admin_m > "$WORK/merge.log" 2>&1 ||
    { echo "  FAIL merge.sh old_$s:"; cat "$WORK/merge.log"; fail=1; }
done
check "merge.sh left the schema to pg_database_owner" "pg_database_owner" "$(schema_owner goat_admin_m id_console_onboard)"
routine
on goat_admin_m old_onboard old_orgs; ok_play "${ON[@]}"
check "the onboarding schema is the login's" "id_console" "$(schema_owner goat_admin_m id_console_onboard)"
check "the org schema is the login's" "id_console" "$(schema_owner goat_admin_m id_console_orgs)"
check "the login reads the merged rows through search_path" "2|o" \
  "$(sql goat_admin_m "SELECT count(*) FROM invites" id_console id_console_onboard)|$(sql goat_admin_m "SELECT name FROM orgs" id_console id_console_orgs)"
check "the login writes after the merged rows" "3" "$(sql goat_admin_m "INSERT INTO invites (who) VALUES ('c') RETURNING id" id_console id_console_onboard)"
check "the old databases are as merge.sh left them" "$OLD" "$(fp old_onboard)$(fp old_orgs)"
on goat_admin_m old_onboard old_orgs; ok_play "${ON[@]}"
check "a second run changes nothing" "changed=0" "$(changed)"

echo "a table the console makes on every start (admin_invites, no schema version)"
sql old_onboard "CREATE TABLE admin_invites (id bigserial PRIMARY KEY, who text)" id_console >/dev/null
on goat_admin_m old_onboard old_orgs; ok_play "${ON[@]}"
check "empty in the old database and absent from goat_admin, it does not stop the role" "changed=0" "$(changed)"
check "the login makes it in its schema of goat_admin on Open" "id_console_onboard" \
  "$(sql goat_admin_m "CREATE TABLE IF NOT EXISTS admin_invites (id bigserial PRIMARY KEY, who text); SELECT n.nspname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE c.relname = 'admin_invites'" id_console id_console_onboard)"
check "and writes to it" "1" "$(sql goat_admin_m "INSERT INTO admin_invites (who) VALUES ('x') RETURNING id" id_console id_console_onboard)"
on goat_admin_m old_onboard old_orgs; ok_play "${ON[@]}"
check "a run after that changes nothing" "changed=0" "$(changed)"
sql old_onboard "CREATE TABLE admin_notes (id int); INSERT INTO admin_notes VALUES (1)" id_console >/dev/null
on goat_admin_m old_onboard old_orgs; refused "rows in a table goat_admin lacks are refused, naming it" "admin_notes" "${ON[@]}"

echo "a database that carries the spock extension (GB-538)"
# postgres:16 has no spock; a stand-in extension of that name is what the
# check reads (pg_extension).
"$DOCKER" exec -i -u root "$PG" sh -s <<'SH' || fail=1
d=$(pg_config --sharedir)/extension
printf "default_version = '1.0'\nschema = spock\n" > "$d/spock.control"
: > "$d/spock--1.0.sql"
SH
REPL='{"spock_mesh_databases": [{"name": "goat_admin_r", "replication_sets": ["id_console"]}]}'
sql postgres "CREATE DATABASE goat_admin_r" >/dev/null
sql goat_admin_r "CREATE EXTENSION spock" >/dev/null
on goat_admin_r r_onboard r_orgs; refused "goat_admin not named in spock_mesh_databases is refused" "GB-538: goat_admin_r carries the spock extension" "${SUPER[@]}" "${ON[@]}"
check "and no schema is made there" "" "$(sql goat_admin_r "SELECT to_regnamespace('id_console_onboard')")"
on goat_admin_r r_onboard r_orgs; ok_play "${SUPER[@]}" "${ON[@]}" -e "$REPL"
check "goat_admin named there: the onboarding schema is the login's" "id_console" "$(schema_owner goat_admin_r id_console_onboard)"
check "and the org schema" "id_console" "$(schema_owner goat_admin_r id_console_orgs)"
on goat_admin_r r_onboard r_orgs; ok_play "${ON[@]}" -e "$REPL"
check "a second, routine run changes nothing" "changed=0" "$(changed)"
sql postgres "CREATE DATABASE own_r_onboard" >/dev/null
sql own_r_onboard "CREATE EXTENSION spock" >/dev/null
refused "the flag false: a store's own database carrying it stays refused" "GB-538: own_r_onboard carries the spock extension" \
  "${SUPER[@]}" -e id_admin_console_onboard_db_name=own_r_onboard -e id_admin_console_org_db_name=own_r_orgs -e admin_stores_database=goat_admin_r -e "$REPL"
refused "and named in spock_mesh_databases, too" "ADR 1165 step A" \
  "${SUPER[@]}" -e id_admin_console_onboard_db_name=own_r_onboard -e id_admin_console_org_db_name=own_r_orgs \
  -e '{"spock_mesh_databases": [{"name": "own_r_onboard", "replication_sets": ["id_console"]}]}'

echo "born with the flag true on an image whose first boot made the old databases"
sql postgres "CREATE DATABASE oi_onboard" >/dev/null
sql postgres "CREATE DATABASE oi_orgs" >/dev/null
check "no goat_admin_oi yet" "0" "$(exists goat_admin_oi)"
on goat_admin_oi oi_onboard oi_orgs; ok_play "${SUPER[@]}" "${ON[@]}"
check "the role makes goat_admin_oi, the bootstrap role's" "postgres" "$(owner_of goat_admin_oi)"
check "both schemas there are the login's" "id_console|id_console" \
  "$(schema_owner goat_admin_oi id_console_onboard)|$(schema_owner goat_admin_oi id_console_orgs)"
check "the login makes its tables there" "id_console_onboard" \
  "$(sql goat_admin_oi "CREATE TABLE schema_migrations (version int); SELECT n.nspname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE c.relname = 'schema_migrations'" id_console id_console_onboard)"
check "the old databases are left as the first boot made them: postgres's" "postgres|postgres" "$(owner_of oi_onboard)|$(owner_of oi_orgs)"
on goat_admin_oi oi_onboard oi_orgs; ok_play "${ON[@]}"
check "a second, routine run changes nothing" "changed=0" "$(changed)"

echo "a schema another role holds"
sql postgres "CREATE DATABASE goat_admin_z" >/dev/null
sql goat_admin_z "CREATE SCHEMA id_console_orgs AUTHORIZATION portal_registry_owner" >/dev/null
on goat_admin_z none_onboard none_orgs; refused "is refused, naming its owner" "belongs to portal_registry_owner" "${ON[@]}"

if [[ $fail -ne 0 ]]; then echo "FAIL"; exit 1; fi
echo "PASS"
