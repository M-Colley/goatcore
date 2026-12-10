#!/usr/bin/env bash
# goat-zenoh-portal-store with admin_stores_shared_database (ADR 1296 D1, D4)
# against a real Postgres (a throwaway container) and the portal binary built
# from this checkout (SCHEMA_TEST_PORTAL_BIN, or built here with go). The role
# runs as on a routine portal deploy (playbook.yml). It checks that:
#   - with the flag false, a new site gets the registry in its own database as
#     before, and no shared database;
#   - with the flag true on a new site: goat_admin is made for the bootstrap
#     role, PUBLIC may not connect, the registry is schema portal_registry
#     there at the build's version, owned by the owner role, with the hub
#     record beside it; no portal_registry database is made; the login
#     connects with search_path portal_registry, writes, and cannot create;
#     a second run changes nothing;
#   - with the flag true on a site whose registry still has rows in its own
#     database, the role refuses with GB-593, naming drive.sh, and writes
#     nothing (no goat_admin), also when goat_admin's schema lacks a table the
#     old database holds;
#   - a site born with the flag true on a postgres-spock image whose first boot
#     still made the old database (empty, postgres's) and no goat_admin: the
#     role makes goat_admin, installs the registry there, and leaves the old
#     database as the first boot made it;
#   - after ops/postgres/admin-stores-merge/merge.sh moved the registry, the
#     role installs over the copy: the rows are there, every function reads
#     schema portal_registry, the hub is recorded in goat_admin, the login
#     works, the old database is as merge.sh left it, and a second run changes
#     nothing;
#   - goat_admin carrying the spock extension is refused (GB-538) unless
#     spock_mesh_databases names it, and then the schema is installed; the
#     registry's own database carrying it stays refused, named or not;
#   - the flag true with portal_store_install_sql false is refused.
set -u
cd "$(dirname "$0")" || exit 1
DOCKER="${DOCKER:-$(command -v docker)}" || { echo "SKIP: no docker"; exit 0; }  # DOCKER=podman for Podman
command -v ansible-playbook >/dev/null || { echo "SKIP: no ansible-playbook"; exit 0; }
WORK="$(mktemp -d)" || exit 1
PG="portal-shared-test-$$"
if [[ -z "${SCHEMA_TEST_PORTAL_BIN:-}" ]]; then
  command -v go >/dev/null || { echo "SKIP: no go and no SCHEMA_TEST_PORTAL_BIN"; exit 0; }
  (cd ../../../../../goat-zenoh-portal && go build -o "$WORK/goat-zenoh-portal" ./cmd/portal) || exit 1
  SCHEMA_TEST_PORTAL_BIN="$WORK/goat-zenoh-portal"
fi
MERGE="$(cd ../../../../../postgres/admin-stores-merge && pwd)/merge.sh"
export SCHEMA_TEST_DOCKER="$DOCKER" SCHEMA_TEST_PG="$PG" SCHEMA_TEST_PORTAL_BIN
export SCHEMA_TEST_STATE="$WORK/portal-running" SCHEMA_TEST_CALLS="$WORK/calls" SCHEMA_TEST_RUNS="$WORK/runs"
export SCHEMA_TEST_IMAGE_LABELS='{"io.goat.zenoh-portal.store":"postgres"}'
export SHARED_TEST_MARKER="$WORK/STORE"
printf 'postgres\n' > "$SHARED_TEST_MARKER"
export PATH="$PWD/../schema/bin:$PATH" ANSIBLE_LOCALHOST_WARNING=False ANSIBLE_INVENTORY_UNPARSED_WARNING=False
ANSIBLE_ROLES_PATH="$(cd ../../.. && pwd)"; export ANSIBLE_ROLES_PATH
trap '"$DOCKER" rm -f "$PG" >/dev/null 2>&1; rm -rf "$WORK"' EXIT
"$DOCKER" run -d --name "$PG" -e POSTGRES_PASSWORD=portal-shared-test "${SCHEMA_TEST_IMAGE:-postgres:16}" >/dev/null || exit 1
for _ in $(seq 60); do "$DOCKER" exec "$PG" pg_isready -h 127.0.0.1 -U postgres >/dev/null 2>&1 && break; sleep 1; done
sql() { # sql <database> <statement> [role] [search_path]
  "$DOCKER" exec -i ${4:+-e "PGOPTIONS=-c search_path=$4"} "$PG" psql -U "${3:-postgres}" -d "$1" -tAXq -v ON_ERROR_STOP=1 -c "$2" 2>&1
}
"$DOCKER" exec "$PG" psql -U postgres -qc "CREATE ROLE portal LOGIN" -c "CREATE ROLE id_console LOGIN" >/dev/null || exit 1
WANT="$("$SCHEMA_TEST_PORTAL_BIN" install-sql --schema-version)"

fail=0
check() { # check <name> <want> <got>
  if [[ "$3" == "$2" ]]; then echo "  ok   $1"; else echo "  FAIL $1: got [$3], want [$2]"; fail=1; fi
}
LOG="$WORK/play.log"
play() { ansible-playbook -i localhost, playbook.yml "$@" > "$LOG" 2>&1; }
ok_play() { play "$@" || { sed -n '1,200p' "$LOG"; fail=1; }; }
changed() { grep -Eo 'changed=[0-9]+' "$LOG" | tail -1; }
refused() { # refused <name> <text the failure names> <play args...>
  local name="$1" text="$2"; shift 2
  if play "$@"; then echo "  FAIL $name: the play passed"; fail=1
  elif grep -qF -- "$text" "$LOG"; then echo "  ok   $name"
  else echo "  FAIL $name: the play failed, but not naming [$text]"; sed -n '1,200p' "$LOG"; fail=1; fi
}
exists() { sql postgres "SELECT count(*) FROM pg_database WHERE datname = '$1'"; }
owner_of() { sql postgres "SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = '$1'"; }
schema_owner() { sql "$1" "SELECT pg_get_userbyid(nspowner) FROM pg_namespace WHERE nspname = '$2'"; }
on() { ON=(-e admin_stores_shared_database=true -e "admin_stores_database=$1" -e "portal_db_name=$2"); }
# Every table of an old store database with its row count and a digest of its
# rows (merge.sh's own fingerprint), for comparing it before and after.
counts() {
  local f
  f="$(DOCKER="$DOCKER" PG_CONTAINER="$PG" STATE_DIR="$WORK/merge-state" bash "$MERGE" "$1" "$1" --print-fingerprint 2>&1)" || { echo "no fingerprint: $f"; return; }
  printf '%s' "$f" | cksum
}
rows() { sql "$1" "SELECT (SELECT count(*) FROM $2.audit_events) || '|' || (SELECT count(*) FROM $2.govern_meta)"; }

echo "the flag false: the registry in its own database, as before"
ok_play -e portal_db_name=off_db -e admin_stores_database=goat_admin_off
check "the registry database is the owner role's" "portal_registry_owner" "$(owner_of off_db)"
check "it is at the build's schema" "$WANT" "$(sql off_db 'SELECT max(version) FROM public.schema_migrations')"
check "no shared database is made" "0" "$(exists goat_admin_off)"

echo "the flag true on a new site"
: > "$SCHEMA_TEST_CALLS"
on goat_admin new_site_registry; ok_play "${ON[@]}"
check "goat_admin is made, the bootstrap role's" "postgres" "$(owner_of goat_admin)"
check "no registry database is made" "0" "$(exists new_site_registry)"
check "PUBLIC may not connect" "false" "$(sql postgres "SELECT has_database_privilege('id_console', 'goat_admin', 'CONNECT')::text")"
check "the schema is the owner role's" "portal_registry_owner" "$(schema_owner goat_admin portal_registry)"
check "it is at the build's schema" "$WANT" "$(sql goat_admin 'SELECT max(version) FROM portal_registry.schema_migrations')"
check "nothing is in public" "0" "$(sql goat_admin "SELECT count(*) FROM pg_class WHERE relnamespace = 'public'::regnamespace")"
check "the hub is recorded beside it" "site_a" "$(sql goat_admin 'SELECT goat_installer.hub_site()' portal)"
check "the login writes through search_path" "" "$(sql goat_admin "INSERT INTO govern_meta (key, value, updated_at) VALUES ('k', 'v', 1)" portal portal_registry)"
check "and reads it back" "v" "$(sql goat_admin "SELECT value FROM govern_meta WHERE key = 'k'" portal portal_registry)"
check "the registry's functions run as the login" "site_a" "$(sql goat_admin 'SELECT portal_hub_site()' portal portal_registry)"
c="$(sql goat_admin 'CREATE TABLE portal_registry.t (a int)' portal)"
check "the login cannot create in its schema" "denied" "$([[ "$c" == *"permission denied"* ]] && echo denied || echo "$c")"
c="$(sql goat_admin 'CREATE SCHEMA mine' portal)"
check "the login cannot create a schema" "denied" "$([[ "$c" == *"permission denied"* ]] && echo denied || echo "$c")"
check "the portal was not stopped" "" "$(tr '\n' ' ' < "$SCHEMA_TEST_CALLS")"
on goat_admin new_site_registry; ok_play "${ON[@]}"
check "a second run changes nothing" "changed=0" "$(changed)"

echo "the flag true where the registry's rows are still in its own database (D4)"
ok_play -e portal_db_name=portal_registry
sql portal_registry "INSERT INTO audit_events (occurred_at, actor, action, target, details)
                     SELECT n, 'a', 'b', 'c', 'd' FROM generate_series(1, 3) n" portal >/dev/null
sql portal_registry "INSERT INTO govern_meta (key, value, updated_at) VALUES ('m', 'v', 1)" portal >/dev/null
BEFORE="$(counts portal_registry)"
on goat_admin_m portal_registry; refused "refused, naming drive.sh" "ops/postgres/admin-stores-merge/drive.sh" "${ON[@]}"
check "with GB-593" "yes" "$(grep -qF GB-593 "$LOG" && echo yes)"
check "nothing is written: no goat_admin_m" "0" "$(exists goat_admin_m)"
sql postgres "CREATE DATABASE goat_admin_x" >/dev/null
sql goat_admin_x "CREATE SCHEMA portal_registry; CREATE TABLE portal_registry.govern_meta (key text)" >/dev/null
on goat_admin_x portal_registry; refused "a schema lacking the old database's tables is refused" "audit_events" "${ON[@]}"
check "and nothing is installed there" "1" "$(sql goat_admin_x "SELECT count(*) FROM pg_class WHERE relnamespace = 'portal_registry'::regnamespace AND relkind = 'r'")"
sql postgres "CREATE DATABASE goat_admin_y" >/dev/null
"$SCHEMA_TEST_PORTAL_BIN" install-sql --owner portal_registry_owner --login portal --schema portal_registry |
  "$DOCKER" exec -i "$PG" psql -U postgres -d goat_admin_y -X -q -v ON_ERROR_STOP=1 >/dev/null || fail=1
on goat_admin_y portal_registry; refused "a schema with every table but no rows, beside an old database with rows, is refused" "holds rows" "${ON[@]}"
check "the old database is unchanged" "$BEFORE" "$(counts portal_registry)"

echo "born with the flag true on an image whose first boot made the old database"
sql postgres "CREATE DATABASE empty_old" >/dev/null
check "no goat_admin_e yet" "0" "$(exists goat_admin_e)"
on goat_admin_e empty_old; ok_play "${ON[@]}"
check "the role makes goat_admin_e, the bootstrap role's" "postgres" "$(owner_of goat_admin_e)"
check "the registry is installed there" "$WANT" "$(sql goat_admin_e 'SELECT max(version) FROM portal_registry.schema_migrations')"
check "the login works there through search_path" "site_a" "$(sql goat_admin_e 'SELECT portal_hub_site()' portal portal_registry)"
check "the old database is left as the first boot made it: postgres's, empty" "postgres|0" \
  "$(owner_of empty_old)|$(sql empty_old "SELECT count(*) FROM pg_class WHERE relnamespace = 'public'::regnamespace")"
on goat_admin_e empty_old; ok_play "${ON[@]}"
check "a second run changes nothing" "changed=0" "$(changed)"

echo "the flag true after merge.sh moved the registry"
DOCKER="$DOCKER" PG_CONTAINER="$PG" STATE_DIR="$WORK/merge-state" bash "$MERGE" portal_registry portal_registry --target goat_admin_m > "$WORK/merge.log" 2>&1 ||
  { echo "  FAIL merge.sh:"; cat "$WORK/merge.log"; fail=1; }
check "merge.sh left the schema without the hub record" "" "$(sql goat_admin_m "SELECT to_regnamespace('goat_installer')")"
check "merge.sh left functions reading public" "yes" "$([[ "$(sql goat_admin_m "SELECT count(*) FROM pg_proc p, unnest(p.proconfig) c WHERE p.pronamespace = 'portal_registry'::regnamespace AND c ~ 'public'")" != 0 ]] && echo yes)"
OLD="$(counts portal_registry)"
on goat_admin_m portal_registry; ok_play "${ON[@]}"
check "the schema is the owner role's" "portal_registry_owner" "$(schema_owner goat_admin_m portal_registry)"
check "every row is there" "3|1" "$(rows goat_admin_m portal_registry)"
check "no function reads public" "0" "$(sql goat_admin_m "SELECT count(*) FROM pg_proc p, unnest(p.proconfig) c WHERE p.pronamespace = 'portal_registry'::regnamespace AND c ~ '(=|, )public(,|$)'")"
check "the hub is recorded in goat_admin" "site_a" "$(sql goat_admin_m 'SELECT goat_installer.hub_site()' portal)"
check "the login reads the merged rows" "v" "$(sql goat_admin_m "SELECT value FROM govern_meta WHERE key = 'm'" portal portal_registry)"
check "the login writes after the merged rows" "4" "$(sql goat_admin_m "INSERT INTO audit_events (occurred_at, actor, action, target, details) VALUES (4, 'a', 'b', 'c', 'd') RETURNING id" portal portal_registry)"
check "the registry's functions run as the login" "site_a" "$(sql goat_admin_m 'SELECT portal_hub_site()' portal portal_registry)"
check "the old database is as merge.sh left it" "$OLD" "$(counts portal_registry)"
on goat_admin_m portal_registry; ok_play "${ON[@]}"
check "a second run changes nothing" "changed=0" "$(changed)"

echo "a database that carries the spock extension (GB-538)"
# postgres:16 has no spock; a stand-in extension of that name is what the
# check reads (pg_extension).
"$DOCKER" exec -i -u root "$PG" sh -s <<'SH' || fail=1
d=$(pg_config --sharedir)/extension
printf "default_version = '1.0'\nschema = spock\n" > "$d/spock.control"
: > "$d/spock--1.0.sql"
SH
REPL='{"spock_mesh_databases": [{"name": "goat_admin_r", "replication_sets": ["portal_registry"]}, {"name": "own_r", "replication_sets": ["portal_registry"]}]}'
sql postgres "CREATE DATABASE goat_admin_r" >/dev/null
sql goat_admin_r "CREATE EXTENSION spock" >/dev/null
on goat_admin_r registry_r; refused "goat_admin not named in spock_mesh_databases is refused" "carries the spock extension" "${ON[@]}"
check "and nothing is installed there" "" "$(sql goat_admin_r "SELECT to_regnamespace('portal_registry')")"
on goat_admin_r registry_r; ok_play "${ON[@]}" -e "$REPL"
check "goat_admin named there: the schema is installed" "$WANT" "$(sql goat_admin_r 'SELECT max(version) FROM portal_registry.schema_migrations')"
check "the login writes through search_path" "" "$(sql goat_admin_r "INSERT INTO govern_meta (key, value, updated_at) VALUES ('r', 'v', 1)" portal portal_registry)"
on goat_admin_r registry_r; ok_play "${ON[@]}" -e "$REPL"
check "a second run changes nothing" "changed=0" "$(changed)"
sql postgres "CREATE DATABASE own_r" >/dev/null
sql own_r "CREATE EXTENSION spock" >/dev/null
refused "the flag false: the registry's own database stays refused, named or not" "carries the spock extension" -e portal_db_name=own_r -e "$REPL"

echo "the flag true needs the installer"
on goat_admin portal_registry_z; refused "portal_store_install_sql false is refused" "portal_store_install_sql is false" "${ON[@]}" -e portal_store_install_sql=false

if [[ $fail -ne 0 ]]; then echo "FAIL"; exit 1; fi
echo "PASS"
