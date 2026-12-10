#!/usr/bin/env bash
# tasks/schema.yml against a real Postgres (a throwaway container) and the
# portal binary built from this checkout (SCHEMA_TEST_PORTAL_BIN, or built here
# with go). It checks that:
#   - with portal_store_install_sql off, install-sql is
#     not run and a database the login owns stays the login's with no schema;
#     the database step creates a new database for the login, or hands it one
#     the init script made, and records the hub; with it on, the role's default
#     (it follows the pinned portal image), the database step
#     creates the database for the owner role and install-sql runs from
#     portal_image;
#   - an install that leaves a public function whose search_path does not end
#     in pg_temp is refused after the install, naming the function (GB-538);
#   - a new registry database belongs to the schema's owner role, which cannot
#     log in, and the portal's login holds DML and no CREATE; a second run
#     changes nothing;
#   - a database the login owns moves to a new database the owner role owns:
#     the portal is stopped first, every row and sequence comes across, the
#     catalog equals a fresh install's, the old database is kept with
#     connections off, and the login writes to the new one;
#   - a function, overload, rule or trigger the login added or changed in its
#     database does not reach the new one;
#   - a table, index or constraint the schema does not have, a column whose
#     type or collation differs from the install's (a type of the login's own
#     included), or a setting the old database's sessions start with fails
#     before the portal is stopped, naming it, and leaves the old database as
#     it was;
#   - a database the login owns at a schema version older than the build's
#     moves in one run: it is copied at its own version, then brought forward
#     to the build's as the owner role;
#   - a version set that is not one the build installs, a schema newer than
#     the build's, or a copy that fails after the portal was stopped, leaves
#     the old database serving, no new database behind, and the portal started
#     again;
#   - a move stopped after its first step, twice, still gives the old
#     database back to its first owner with its connection limit, and a
#     failed copy gives a database the bootstrap role owned its connection
#     limit back;
#   - a failure after the move committed says the registry moved;
#   - a setting on the registry database that names a role does not change
#     the role the play's sessions run as;
#   - a new registry database starts from template0;
#   - a registry database made by the deploy's own step, whose public schema
#     let every role create, gets the schema when public is empty and is
#     refused before any schema version when the login added something there,
#     a table named like the schema's own included; a session of the login
#     still open when the deploy starts is ended and what it had not
#     committed is not there, also when CREATE was taken from the login by
#     hand before the deploy, while a session of the login that holds no
#     transaction id is kept; a database with a prepared transaction is
#     refused before any schema version, naming it; a public schema that belongs to another role is
#     refused, naming the step; the deploy's own create statement leaves the
#     login no CREATE on public;
#   - the kept database is removed only by its exact name, and naming it once
#     it is gone is a note, not a failure.
#   - a goatnet that sets goatnet_hub_site and no goatnet_site (not in island
#     mode) deploys: the build's schema is installed and no hub is recorded;
#     naming the site later records it;
# Each case's own result is checked.
set -u
cd "$(dirname "$0")" || exit 1
DOCKER="$(command -v docker)" || { echo "SKIP: no docker"; exit 0; }
command -v ansible-playbook >/dev/null || { echo "SKIP: no ansible-playbook"; exit 0; }
WORK="$(mktemp -d)" || exit 1
PG="portal-schema-test-$$"
if [[ -z "${SCHEMA_TEST_PORTAL_BIN:-}" ]]; then
  command -v go >/dev/null || { echo "SKIP: no go and no SCHEMA_TEST_PORTAL_BIN"; exit 0; }
  (cd ../../../../../goat-zenoh-portal && go build -o "$WORK/goat-zenoh-portal" ./cmd/portal) || exit 1
  SCHEMA_TEST_PORTAL_BIN="$WORK/goat-zenoh-portal"
fi
export SCHEMA_TEST_DOCKER="$DOCKER" SCHEMA_TEST_PG="$PG" SCHEMA_TEST_PORTAL_BIN
export SCHEMA_TEST_STATE="$WORK/portal-running" SCHEMA_TEST_CALLS="$WORK/calls"
export SCHEMA_TEST_RUNS="$WORK/runs"
export PATH="$PWD/bin:$PATH" ANSIBLE_LOCALHOST_WARNING=False ANSIBLE_INVENTORY_UNPARSED_WARNING=False
trap '"$DOCKER" rm -f "$PG" >/dev/null 2>&1; rm -rf "$WORK"' EXIT
"$DOCKER" run -d --name "$PG" -e POSTGRES_PASSWORD=portal-schema-test "${SCHEMA_TEST_IMAGE:-postgres:16}" \
  -c max_prepared_transactions=5 >/dev/null || exit 1
for _ in $(seq 60); do "$DOCKER" exec "$PG" pg_isready -h 127.0.0.1 -U postgres >/dev/null 2>&1 && break; sleep 1; done
sql() { # sql <database> <statement> [role]
  "$DOCKER" exec -i "$PG" psql -U "${3:-postgres}" -d "$1" -tAXq -v ON_ERROR_STOP=1 -c "$2" 2>&1
}
"$DOCKER" exec "$PG" psql -U postgres -qc "CREATE ROLE portal LOGIN" -c "CREATE ROLE portal_registry_owner NOLOGIN" \
  -c "CREATE ROLE legacy_owner NOLOGIN" >/dev/null || exit 1
# A reference install: what a new registry database holds.
sql postgres "CREATE DATABASE reference OWNER portal_registry_owner" >/dev/null || exit 1
"$SCHEMA_TEST_PORTAL_BIN" install-sql --owner portal_registry_owner --login portal |
  "$DOCKER" exec -i "$PG" psql -U postgres -d reference -X -q -v ON_ERROR_STOP=1 >/dev/null || exit 1
WANT="$("$SCHEMA_TEST_PORTAL_BIN" install-sql --schema-version)"

# A registry database as the portal left it before the installer owned the
# schema: the portal's login owns the database and everything in it, at the
# build's schema, with rows in two tables.
legacy() { # legacy <database>
  sql postgres "CREATE DATABASE $1 OWNER portal" >/dev/null || return 1
  "$SCHEMA_TEST_PORTAL_BIN" install-sql --owner legacy_owner --login portal |
    "$DOCKER" exec -i "$PG" psql -U postgres -d "$1" -X -q -v ON_ERROR_STOP=1 >/dev/null || return 1
  sql "$1" "REASSIGN OWNED BY legacy_owner TO portal" >/dev/null || return 1
  sql "$1" "ALTER DATABASE $1 OWNER TO portal; GRANT ALL ON SCHEMA public TO portal" >/dev/null || return 1
  sql "$1" "INSERT INTO audit_events (occurred_at, actor, action, target, details)
            SELECT n, 'a', 'b', 'c', 'd' FROM generate_series(1, 3) n;
            INSERT INTO govern_meta (key, value, updated_at) VALUES ('k', 'v', 1)" portal >/dev/null
}

# The same, at an older schema version: what a portal that migrated its own
# database left when its build carried versions up to <version>.
legacy_at() { # legacy_at <database> <version>
  sql postgres "CREATE DATABASE $1 OWNER portal" >/dev/null || return 1
  "$SCHEMA_TEST_PORTAL_BIN" install-sql --owner legacy_owner --login portal --upto "$2" |
    "$DOCKER" exec -i "$PG" psql -U postgres -d "$1" -X -q -v ON_ERROR_STOP=1 >/dev/null || return 1
  sql "$1" "REASSIGN OWNED BY legacy_owner TO portal" >/dev/null || return 1
  sql "$1" "ALTER DATABASE $1 OWNER TO portal; GRANT ALL ON SCHEMA public TO portal" >/dev/null || return 1
  sql "$1" "INSERT INTO audit_events (occurred_at, actor, action, target, details)
            SELECT n, 'a', 'b', 'c', 'd' FROM generate_series(1, 3) n;
            INSERT INTO govern_meta (key, value, updated_at) VALUES ('k', 'v', 1)" portal >/dev/null
}

# Every object in the public schema with its owner, definition and grants, and
# the database-wide objects a login could add.
FINGERPRINT="$(cat <<'SQL'
SET search_path = pg_catalog, pg_temp;
SELECT x FROM (
  SELECT 'rel|' || c.relname || '|' || c.relkind::text || '|' || pg_get_userbyid(c.relowner) || '|' || coalesce(c.relacl::text, '') AS x
    FROM pg_class c WHERE c.relnamespace = 'public'::regnamespace
  UNION ALL SELECT 'col|' || a.attrelid::regclass || '|' || a.attnum || '|' || a.attname || '|' || format_type(a.atttypid, a.atttypmod)
    FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid
   WHERE c.relnamespace = 'public'::regnamespace AND a.attnum > 0 AND NOT a.attisdropped
  UNION ALL SELECT 'def|' || d.adrelid::regclass || '|' || d.adnum || '|' || pg_get_expr(d.adbin, d.adrelid) FROM pg_attrdef d
    JOIN pg_class c ON c.oid = d.adrelid WHERE c.relnamespace = 'public'::regnamespace
  UNION ALL SELECT 'fn|' || p.proname || '(' || pg_get_function_identity_arguments(p.oid) || ')|' || md5(p.prosrc) || '|'
                   || pg_get_userbyid(p.proowner) || '|' || coalesce(p.proacl::text, '') || '|' || p.prosecdef
    FROM pg_proc p WHERE p.pronamespace = 'public'::regnamespace
  UNION ALL SELECT 'trg|' || t.tgrelid::regclass || '|' || t.tgname || '|' || t.tgenabled::text || '|' || md5(pg_get_triggerdef(t.oid))
    FROM pg_trigger t WHERE NOT t.tgisinternal
  UNION ALL SELECT 'rule|' || r.ev_class::regclass || '|' || r.rulename || '|' || md5(pg_get_ruledef(r.oid)) FROM pg_rewrite r
    JOIN pg_class c ON c.oid = r.ev_class WHERE c.relnamespace = 'public'::regnamespace
  UNION ALL SELECT 'pol|' || p.polrelid::regclass || '|' || p.polname FROM pg_policy p
  UNION ALL SELECT 'rls|' || c.relname FROM pg_class c WHERE c.relnamespace = 'public'::regnamespace AND c.relrowsecurity
  UNION ALL SELECT 'type|' || t.typname || '|' || t.typtype::text || '|' || pg_get_userbyid(t.typowner) FROM pg_type t
   WHERE t.typnamespace = 'public'::regnamespace AND t.typrelid = 0 AND t.typelem = 0
  UNION ALL SELECT 'cast|' || c.oid FROM pg_cast c WHERE c.oid >= 16384
  UNION ALL SELECT 'op|' || o.oprname FROM pg_operator o WHERE o.oid >= 16384
  UNION ALL SELECT 'defacl|' || d.defaclrole::regrole || '|' || d.defaclobjtype::text FROM pg_default_acl d
  UNION ALL SELECT 'ns|' || n.nspname || '|' || pg_get_userbyid(n.nspowner) || '|' || coalesce(n.nspacl::text, '') FROM pg_namespace n
   WHERE n.nspname NOT LIKE 'pg\_%' AND n.nspname NOT IN ('information_schema', 'goat_installer')
  UNION ALL SELECT 'ext|' || e.extname FROM pg_extension e
) f ORDER BY x;
SQL
)"
fingerprint() { sql "$1" "$FINGERPRINT"; }
same_catalog() { # same_catalog <name> <database>: its catalog against the reference install's
  local d
  d="$(diff <(fingerprint reference) <(fingerprint "$2"))"
  if [[ -z "$d" ]]; then echo "  ok   $1"; else echo "  FAIL $1:"; echo "$d" | head -40; fail=1; fi
}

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
owner_of() { sql postgres "SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = '$1'"; }
exists() { sql postgres "SELECT count(*) FROM pg_database WHERE datname = '$1'"; }
calls() { tr '\n' ' ' < "$SCHEMA_TEST_CALLS" 2>/dev/null | sed 's/ $//'; }
running() { : > "$SCHEMA_TEST_CALLS"; echo true > "$SCHEMA_TEST_STATE"; }

echo "a new registry database"
running
ok_play
check "the owner role owns the database" "portal_registry_owner" "$(owner_of portal_registry)"
check "it is at the build's schema" "$WANT" "$(sql portal_registry 'SELECT max(version) FROM public.schema_migrations')"
same_catalog "its catalog is a fresh install's" portal_registry
check "the login writes a row" "" "$(sql portal_registry "INSERT INTO govern_meta (key, value, updated_at) VALUES ('k', 'v', 1)" portal)"
c="$(sql portal_registry 'CREATE TABLE public.t (a int)' portal)"
check "the login cannot create a table" "denied" "$([[ "$c" == *"permission denied"* ]] && echo denied || echo "$c")"
check "the hub is recorded" "site_a" "$(sql portal_registry 'SELECT goat_installer.hub_site()' portal)"
check "the portal was not stopped" "" "$(calls)"
ok_play
check "a second run changes nothing" "changed=0" "$(changed)"
check "install-sql ran from portal_image" "goat-zenoh-portal:schema-test install-sql" "$(sort -u "$SCHEMA_TEST_RUNS")"

echo "a hub site and no site name: a goatnet not in island mode"
running
ok_play -e portal_db_name=hub_no_site -e goatnet_site=
check "the deploy passes and installs the build's schema" "$WANT" "$(sql hub_no_site 'SELECT max(version) FROM public.schema_migrations')"
check "no hub is recorded" "" "$(sql hub_no_site 'SELECT goat_installer.hub_site()' portal)"
check "no site name is recorded" "" "$(sql hub_no_site 'SELECT goat_installer.site_name()' portal)"
grep -qF "the installer records no hub" "$LOG" && echo "  ok   the run says why no hub is recorded" || { echo "  FAIL the run does not say why no hub is recorded"; fail=1; }
ok_play -e portal_db_name=hub_no_site
check "naming the site later records the hub" "site_a" "$(sql hub_no_site 'SELECT goat_installer.hub_site()' portal)"

echo "portal_store_install_sql off"
running
: > "$SCHEMA_TEST_RUNS"
sql postgres "CREATE DATABASE off_login OWNER portal" >/dev/null
ok_play -e portal_db_name=off_login -e portal_store_install_sql=false
check "install-sql is not run" "" "$(cat "$SCHEMA_TEST_RUNS")"
check "the database stays the login's" "portal" "$(owner_of off_login)"
check "no schema is installed" "" "$(sql off_login "SELECT to_regclass('public.schema_migrations')")"
check "the portal was not stopped" "" "$(calls)"
check "nothing changes" "changed=0" "$(changed)"

dplay() { ansible-playbook -i localhost, database.yml "$@" > "$LOG" 2>&1 || { sed -n '1,200p' "$LOG"; fail=1; }; }
echo "the registry database with portal_store_install_sql off"
dplay -e portal_db_name=db_off -e portal_store_install_sql=false
check "a new database is the login's" "portal" "$(owner_of db_off)"
check "the hub is recorded" "site_a" "$(sql db_off 'SELECT goat_installer.hub_site()' portal)"
sql postgres "CREATE DATABASE db_off_init" >/dev/null
dplay -e portal_db_name=db_off_init -e portal_store_install_sql=false
check "one the init script made is handed to the login" "portal" "$(owner_of db_off_init)"
dplay -e portal_db_name=db_off_init -e portal_store_install_sql=false
check "a second run changes nothing" "changed=0" "$(changed)"
echo "the registry database with the role's default (on)"
: > "$SCHEMA_TEST_RUNS"
dplay -e portal_db_name=db_on
check "a new database is the owner role's" "portal_registry_owner" "$(owner_of db_on)"
check "the hub waits for the schema install" "" "$(sql db_on "SELECT to_regnamespace('goat_installer')")"
check "install-sql is not run by the database step" "" "$(cat "$SCHEMA_TEST_RUNS")"

echo "the SQLite import's version 1 database"
running
ok_play -e portal_db_name=imported -e portal_registry_install_upto=1
check "it stops at version 1" "1" "$(sql imported 'SELECT max(version) FROM public.schema_migrations')"
check "the login may set a sequence for the import" "" "$(sql imported "SELECT setval('public.audit_events_id_seq', 7)" portal | grep -v '^7$')"
ok_play -e portal_db_name=imported
check "the next full run installs the rest" "$WANT" "$(sql imported 'SELECT max(version) FROM public.schema_migrations')"
s="$(sql imported "SELECT setval('public.audit_events_id_seq', 8)" portal)"
check "and the login may no longer set it" "denied" "$([[ "$s" == *"permission denied"* ]] && echo denied || echo "$s")"
same_catalog "its catalog is a fresh install's" imported
check "the portal was not stopped" "" "$(calls)"

echo "a database the login owns"
legacy legacy || exit 1
running
ok_play -e portal_db_name=legacy
check "the portal is stopped once, before the copy" "stop goat-zenoh-portal" "$(calls)"
check "the owner role owns the database" "portal_registry_owner" "$(owner_of legacy)"
same_catalog "its catalog is a fresh install's" legacy
check "every row came across" "3|1" "$(sql legacy 'SELECT (SELECT count(*) FROM public.audit_events) || $$|$$ || (SELECT count(*) FROM public.govern_meta)')"
check "the login writes a row after the copied ones" "4" "$(sql legacy "INSERT INTO audit_events (occurred_at, actor, action, target, details) VALUES (4, 'a', 'b', 'c', 'd') RETURNING id" portal)"
KEPT="$(sql postgres "SELECT datname FROM pg_database WHERE datname LIKE 'legacy\_before\_installer\_%'")"
check "the old database is kept under a dated name" "yes" "$([[ "$KEPT" =~ ^legacy_before_installer_[0-9]{12}$ ]] && echo yes)"
check "the old database is kept, connections off, owned by the owner role" "false|portal_registry_owner" \
  "$(sql postgres "SELECT datallowconn || '|' || pg_get_userbyid(datdba) FROM pg_database WHERE datname = '$KEPT'")"
check "no new database is left behind" "0" "$(exists legacy_next)"
check "the play names the kept database" "yes" "$(grep -qF "kept as $KEPT" "$LOG" && echo yes)"
running
ok_play -e portal_db_name=legacy
check "a second run changes nothing" "changed=0" "$(changed)"
check "a second run stops nothing" "" "$(calls)"
check "a second run keeps no second database" "1" "$(sql postgres "SELECT count(*) FROM pg_database WHERE datname LIKE 'legacy\_before\_installer\_%'")"

echo "objects the login added or changed in its database"
legacy legacy_p || exit 1
check "the login changes a function, adds an overload, a rule and a trigger" "" "$("$DOCKER" exec -i "$PG" psql -U portal -d legacy_p -tAXq -v ON_ERROR_STOP=1 2>&1 <<'SQL'
CREATE OR REPLACE FUNCTION public.portal_hub_site() RETURNS text LANGUAGE sql AS $f$ SELECT 'p' $f$;
CREATE FUNCTION public.portal_site(p text) RETURNS text LANGUAGE sql AS $f$ SELECT 'p' $f$;
CREATE RULE goat_t_rule AS ON INSERT TO public.slots DO ALSO NOTIFY goat_t;
CREATE FUNCTION public.goat_t_trg() RETURNS trigger LANGUAGE plpgsql AS $f$ BEGIN RETURN NEW; END $f$;
CREATE TRIGGER goat_t_trg BEFORE INSERT ON public.govern_meta FOR EACH ROW EXECUTE FUNCTION public.goat_t_trg();
SQL
)"
running
ok_play -e portal_db_name=legacy_p
check "the owner role owns the database" "portal_registry_owner" "$(owner_of legacy_p)"
same_catalog "none of them is in the new database" legacy_p
check "every row came across" "3|1" "$(sql legacy_p 'SELECT (SELECT count(*) FROM public.audit_events) || $$|$$ || (SELECT count(*) FROM public.govern_meta)')"

echo "refused before the portal stops"
legacy legacy_c || exit 1
sql legacy_c "CREATE TABLE public.notes (a int)" portal >/dev/null
running
refused "a table the schema does not have" "public.notes" -e portal_db_name=legacy_c
legacy legacy_d || exit 1
sql legacy_d "ALTER TABLE public.govern_meta ALTER COLUMN value TYPE varchar(64)" portal >/dev/null
refused "a column whose type differs from the install's" "govern_meta.value" -e portal_db_name=legacy_d
legacy legacy_g || exit 1
sql legacy_g "CREATE INDEX govern_meta_updated_at_idx ON public.govern_meta (updated_at)" portal >/dev/null
refused "an index the schema does not have" "govern_meta_updated_at_idx" -e portal_db_name=legacy_g
legacy legacy_h || exit 1
sql legacy_h "ALTER TABLE public.govern_meta ADD CONSTRAINT govern_meta_key_length CHECK (length(key) < 200)" portal >/dev/null
refused "a constraint the schema does not have" "govern_meta_key_length" -e portal_db_name=legacy_h
legacy legacy_i || exit 1
check "the login moves a column to another collation" "" "$(sql legacy_i 'ALTER TABLE public.govern_meta ALTER COLUMN value TYPE text COLLATE "POSIX"' portal)"
refused "a column whose collation differs from the install's" "govern_meta.value" -e portal_db_name=legacy_i
legacy legacy_j || exit 1
sql legacy_j "ALTER DATABASE legacy_j SET work_mem = '8MB'" portal >/dev/null
refused "a setting the database's sessions start with" "work_mem=8MB" -e portal_db_name=legacy_j
legacy legacy_k || exit 1
check "the login moves a column to a type of its own" "" "$(sql legacy_k 'CREATE DOMAIN public.goat_t_text AS text; ALTER TABLE public.govern_meta ALTER COLUMN value TYPE public.goat_t_text' portal)"
refused "a column whose type is the login's own" "govern_meta.value" -e portal_db_name=legacy_k
check "the refusal names the type once with its schema" "type public.goat_t_text" "$(grep -oF 'type public.goat_t_text' "$LOG" | head -1)"
check "and not twice" "" "$(grep -F 'public.public.' "$LOG")"
for d in legacy_c legacy_d legacy_g legacy_h legacy_i legacy_j legacy_k; do
  check "$d is still the login's" "portal" "$(owner_of "$d")"
  check "$d has no new database behind it" "0" "$(exists "${d}_next")"
done
check "none of them stopped the portal" "" "$(calls)"

echo "a database the login owns, at a schema version older than the build's"
# As a portal from before the installer left it: its own migrations, up to the
# last version such a portal carries, all of it the login's, with rows.
OLD=17
legacy_at legacy_e "$OLD" || exit 1
running
: > "$SCHEMA_TEST_RUNS"
ok_play -e portal_db_name=legacy_e
check "it moves in one run, the portal stopped once" "stop goat-zenoh-portal" "$(calls)"
check "the owner role owns the database" "portal_registry_owner" "$(owner_of legacy_e)"
check "it ends at the build's schema" "$WANT" "$(sql legacy_e 'SELECT max(version) FROM public.schema_migrations')"
check "every version up to the build's is recorded once" "$WANT|$WANT" "$(sql legacy_e 'SELECT count(*) || $$|$$ || count(DISTINCT version) FROM public.schema_migrations')"
same_catalog "its catalog is a fresh install's" legacy_e
check "every row came across" "3|1" "$(sql legacy_e 'SELECT (SELECT count(*) FROM public.audit_events) || $$|$$ || (SELECT count(*) FROM public.govern_meta)')"
check "the login writes a row after the copied ones" "4" "$(sql legacy_e "INSERT INTO audit_events (occurred_at, actor, action, target, details) VALUES (4, 'a', 'b', 'c', 'd') RETURNING id" portal)"
check "the old database is kept, connections off" "false" \
  "$(sql postgres "SELECT datallowconn || '' FROM pg_database WHERE datname LIKE 'legacy\_e\_before\_installer\_%'")"
check "no new database is left behind" "0" "$(exists legacy_e_next)"
running
ok_play -e portal_db_name=legacy_e
check "a second run changes nothing" "changed=0" "$(changed)"

echo "a database the login owns, its versions not the build's own"
legacy legacy_l || exit 1
sql legacy_l "DELETE FROM public.schema_migrations WHERE version = 5" >/dev/null
running
refused "the play fails, naming both sets" "the registry moves only from a version the build installs" -e portal_db_name=legacy_l
check "the portal is started again" "stop goat-zenoh-portal start goat-zenoh-portal" "$(calls)"
check "the old database is the login's again, with its connection limit" "portal|-1" \
  "$(sql postgres "SELECT pg_get_userbyid(datdba) || '|' || datconnlimit FROM pg_database WHERE datname = 'legacy_l'")"
check "no new database is left behind" "0" "$(exists legacy_l_next)"

echo "a database the login owns, at a schema version newer than the build's"
legacy legacy_newer || exit 1
sql legacy_newer "INSERT INTO public.schema_migrations (version, applied_at) VALUES ($((WANT + 1)), 1)" >/dev/null
running
refused "the play fails, naming both versions" "version $((WANT + 1)), newer than the version $WANT this build installs" -e portal_db_name=legacy_newer
check "the portal is started again" "stop goat-zenoh-portal start goat-zenoh-portal" "$(calls)"
check "the old database is the login's again" "portal" "$(owner_of legacy_newer)"
check "no new database is left behind" "0" "$(exists legacy_newer_next)"

echo "a copy that fails after the portal stopped"
legacy legacy_f || exit 1
running
export SCHEMA_TEST_ON_STOP="$DOCKER exec $PG psql -U postgres -d legacy_f_next -qc \"INSERT INTO public.govern_meta (key, value, updated_at) VALUES ('k', 'x', 2)\""
refused "the play fails" "legacy_f" -e portal_db_name=legacy_f
unset SCHEMA_TEST_ON_STOP
check "the portal is started again" "stop goat-zenoh-portal start goat-zenoh-portal" "$(calls)"
check "the old database is still the login's" "portal" "$(owner_of legacy_f)"
check "the login reaches it and writes" "" "$(sql legacy_f "INSERT INTO govern_meta (key, value, updated_at) VALUES ('k2', 'v', 1)" portal)"
check "no new database is left behind" "0" "$(exists legacy_f_next)"
check "nothing was kept" "0" "$(sql postgres "SELECT count(*) FROM pg_database WHERE datname LIKE 'legacy\_f\_before\_installer\_%'")"

echo "a move stopped after its first step, twice"
# The script run by hand, as the play runs it; a setting added after the
# check stops the copy right after its first step, with nothing given back.
"$DOCKER" exec -i "$PG" sh -c 'cat > /tmp/registry-schema.sh' < ../../files/registry-schema.sh || exit 1
rs() { "$DOCKER" exec -i "$PG" sh /tmp/registry-schema.sh "$1" legacy_s portal_registry_owner portal "${@:2}"; }
legacy legacy_s || exit 1
sql postgres "ALTER DATABASE legacy_s CONNECTION LIMIT 7" >/dev/null
for attempt in 1 2; do
  "$SCHEMA_TEST_PORTAL_BIN" install-sql --owner portal_registry_owner --login portal | rs check >/dev/null 2>&1
  sql postgres "ALTER DATABASE legacy_s SET work_mem = '8MB'" >/dev/null
  rs copy >/dev/null 2>&1 && { echo "  FAIL attempt $attempt: the copy passed"; fail=1; }
  sql postgres "ALTER DATABASE legacy_s RESET ALL" >/dev/null
done
check "the database is closed after the stopped steps" "postgres|0" \
  "$(sql postgres "SELECT pg_get_userbyid(datdba) || '|' || datconnlimit FROM pg_database WHERE datname = 'legacy_s'")"
check "its state names the first owner and limit" "state=cutover owner=portal connlimit=7 version=$WANT" "$(rs state)"
running
export SCHEMA_TEST_ON_STOP="$DOCKER exec $PG psql -U postgres -d legacy_s_next -qc \"INSERT INTO public.govern_meta (key, value, updated_at) VALUES ('k', 'x', 2)\""
refused "a third attempt that fails" "legacy_s is as it was" -e portal_db_name=legacy_s
unset SCHEMA_TEST_ON_STOP
check "the old database is the login's again, with its connection limit" "portal|7" \
  "$(sql postgres "SELECT pg_get_userbyid(datdba) || '|' || datconnlimit FROM pg_database WHERE datname = 'legacy_s'")"
check "the login reaches it and writes" "" "$(sql legacy_s "INSERT INTO govern_meta (key, value, updated_at) VALUES ('k2', 'v', 1)" portal)"

echo "a failed copy of a database the bootstrap role owns"
legacy legacy_n || exit 1
sql postgres "ALTER DATABASE legacy_n OWNER TO postgres" >/dev/null
running
export SCHEMA_TEST_ON_STOP="$DOCKER exec $PG psql -U postgres -d legacy_n_next -qc \"INSERT INTO public.govern_meta (key, value, updated_at) VALUES ('k', 'x', 2)\""
refused "the play fails" "legacy_n is as it was" -e portal_db_name=legacy_n
unset SCHEMA_TEST_ON_STOP
check "its owner and connection limit are as they were" "postgres|-1" \
  "$(sql postgres "SELECT pg_get_userbyid(datdba) || '|' || datconnlimit FROM pg_database WHERE datname = 'legacy_n'")"
check "no new database is left behind" "0" "$(exists legacy_n_next)"

echo "a failure after the move committed"
legacy legacy_m || exit 1
running
export SCHEMA_TEST_FAIL_AFTER=copy
refused "the play fails, saying the registry moved" "the registry moved" -e portal_db_name=legacy_m
unset SCHEMA_TEST_FAIL_AFTER
check "it does not say the old database is as it was" "" "$(grep -F "is as it was" "$LOG")"
check "the portal is started again" "stop goat-zenoh-portal start goat-zenoh-portal" "$(calls)"
check "the owner role owns the database" "portal_registry_owner" "$(owner_of legacy_m)"
check "the old database is kept, connections off, owned by the owner role" "false|portal_registry_owner" \
  "$(sql postgres "SELECT datallowconn || '|' || pg_get_userbyid(datdba) FROM pg_database WHERE datname LIKE 'legacy\_m\_before\_installer\_%'")"
running
ok_play -e portal_db_name=legacy_m
check "the next run records the hub the failed one did not" "site_a" "$(sql legacy_m 'SELECT goat_installer.hub_site()' portal)"
check "and stops nothing" "" "$(calls)"
ok_play -e portal_db_name=legacy_m
check "the run after that changes nothing" "changed=0" "$(changed)"

echo "a setting on the registry database that names a role"
sql postgres "ALTER DATABASE portal_registry SET role = 'portal'" >/dev/null
running
if play; then echo "  ok   the next run passes"
else echo "  FAIL the next run passes:"; grep -oE '"stderr": "[^"]*' "$LOG" | head -3; fail=1; fi
check "and changes nothing" "changed=0" "$(changed)"
check "the hub is still recorded" "site_a" "$(sql portal_registry 'SELECT goat_installer.hub_site()' portal)"
sql postgres "ALTER DATABASE portal_registry RESET ALL" >/dev/null

echo "a new registry database starts from template0"
sql template1 "CREATE TABLE public.goat_t_template (a int)" >/dev/null
running
ok_play -e portal_db_name=fresh_t
same_catalog "a table in template1 is not in it" fresh_t
sql template1 "DROP TABLE public.goat_t_template" >/dev/null

echo "a registry database whose public schema let every role create"
sql template1 "GRANT CREATE ON SCHEMA public TO PUBLIC" >/dev/null
sql postgres "CREATE DATABASE open_a OWNER portal_registry_owner" >/dev/null
sql postgres "CREATE DATABASE open_b OWNER portal_registry_owner" >/dev/null
sql template1 "REVOKE CREATE ON SCHEMA public FROM PUBLIC" >/dev/null
check "the login could create in its public schema" "t" "$(sql open_a "SELECT has_schema_privilege('portal', 'public', 'CREATE')" portal)"
running
ok_play -e portal_db_name=open_a
same_catalog "with nothing in public it gets the schema" open_a
check "the login adds a function in public" "" "$(sql open_b "CREATE FUNCTION public.goat_t_fn() RETURNS int LANGUAGE sql AS 'SELECT 1'" portal)"
refused "the play fails, naming what public holds" "open_b's public schema holds" -e portal_db_name=open_b
check "no schema version was installed" "" "$(sql open_b "SELECT to_regclass('public.schema_migrations')")"
check "the login can no longer create there" "f" "$(sql open_b "SELECT has_schema_privilege('portal', 'public', 'CREATE')" portal)"
sql template1 "GRANT CREATE ON SCHEMA public TO PUBLIC" >/dev/null
sql postgres "CREATE DATABASE open_c OWNER portal_registry_owner" >/dev/null
sql postgres "CREATE DATABASE open_d OWNER portal_registry_owner" >/dev/null
DEPLOY_CREATE="$(sed -n 's/^ *\(CREATE DATABASE {{ portal_db_name }} .*;\)$/\1/p' ../../tasks/registry-database.yml)"
DEPLOY_CREATE="${DEPLOY_CREATE//'{{ portal_db_name }}'/deploy_made}"
check "the deploy's create statement runs" "" "$(sql postgres "${DEPLOY_CREATE//':"owner"'/portal_registry_owner}")"
sql template1 "REVOKE CREATE ON SCHEMA public FROM PUBLIC" >/dev/null
check "the deploy's create statement leaves the login no CREATE on public" "f" "$(sql deploy_made "SELECT has_schema_privilege('portal', 'public', 'CREATE')" portal)"
check "the login adds a table named like the schema's own" "" "$(sql open_c "CREATE TABLE public.schema_migrations (version integer PRIMARY KEY, applied_at bigint NOT NULL)" portal)"
refused "the play fails, naming the table" "relation public.schema_migrations" -e portal_db_name=open_c
check "the refusal carries its code" "yes" "$(grep -qF 'GB-538: ' "$LOG" && echo yes)"
check "no schema version was recorded" "0" "$(sql open_c 'SELECT count(*) FROM public.schema_migrations')"
"$DOCKER" exec -i "$PG" psql -U portal -d open_d -qX >/dev/null 2>&1 <<'SQL' &
BEGIN;
CREATE FUNCTION public.goat_t_open() RETURNS int LANGUAGE sql AS 'SELECT 2';
SELECT pg_sleep(120);
COMMIT;
SQL
open_session=$!
for _ in $(seq 30); do
  [[ "$(sql postgres "SELECT count(*) FROM pg_stat_activity WHERE datname = 'open_d' AND usename = 'portal' AND query LIKE '%pg_sleep%'")" == 1 ]] && break; sleep 1
done
running
ok_play -e portal_db_name=open_d
check "a session of the login open when the deploy started has ended" "0" "$(sql postgres "SELECT count(*) FROM pg_stat_activity WHERE datname = 'open_d' AND usename = 'portal'")"
sql postgres "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = 'open_d' AND usename = 'portal'" >/dev/null
wait "$open_session"
check "what it had not committed is not there" "" "$(sql open_d "SELECT to_regprocedure('public.goat_t_open()')")"
same_catalog "the registry gets the schema" open_d
# The database the deploy's create statement made above.
sql postgres "ALTER DATABASE deploy_made RENAME TO open_e" >/dev/null
sql open_e "GRANT CREATE ON SCHEMA public TO portal" >/dev/null
"$DOCKER" exec -i "$PG" psql -U portal -d open_e -qX >/dev/null 2>&1 <<'SQL' &
BEGIN;
CREATE FUNCTION public.goat_t_open_e() RETURNS int LANGUAGE sql AS 'SELECT 3';
SELECT pg_sleep(120);
COMMIT;
SQL
open_e_session=$!
"$DOCKER" exec "$PG" psql -U portal -d open_e -qXc "SELECT pg_sleep(120)" >/dev/null 2>&1 &
idle_session=$!
for _ in $(seq 30); do
  [[ "$(sql postgres "SELECT count(*) FROM pg_stat_activity WHERE datname = 'open_e' AND usename = 'portal' AND query LIKE '%pg_sleep%'")" == 2 ]] && break; sleep 1
done
sql open_e "REVOKE CREATE ON SCHEMA public FROM portal" >/dev/null
running
ok_play -e portal_db_name=open_e
check "a session of the login holding a transaction id has ended, though CREATE was taken by hand" "0" \
  "$(sql postgres "SELECT count(*) FROM pg_stat_activity WHERE datname = 'open_e' AND usename = 'portal' AND backend_xid IS NOT NULL")"
check "a session of the login holding none is kept" "1" "$(sql postgres "SELECT count(*) FROM pg_stat_activity WHERE datname = 'open_e' AND usename = 'portal'")"
sql postgres "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = 'open_e' AND usename = 'portal'" >/dev/null
wait "$open_e_session" "$idle_session"
check "what it had not committed is not there" "" "$(sql open_e "SELECT to_regprocedure('public.goat_t_open_e()')")"
same_catalog "the registry gets the schema" open_e
sql postgres "CREATE DATABASE prepared_x OWNER portal_registry_owner TEMPLATE template0" >/dev/null
sql prepared_x "GRANT CREATE ON SCHEMA public TO portal" >/dev/null
check "the login prepares a transaction" "" "$(printf '%s\n' 'BEGIN;' 'CREATE TABLE public.goat_t_px (a int);' "PREPARE TRANSACTION 'goat_t_px';" |
  "$DOCKER" exec -i "$PG" psql -U portal -d prepared_x -qtAX -v ON_ERROR_STOP=1 2>&1)"
sql prepared_x "REVOKE CREATE ON SCHEMA public FROM portal" >/dev/null
running
refused "a database with a prepared transaction" "prepared transactions (goat_t_px)" -e portal_db_name=prepared_x
check "that refusal carries its code" "yes" "$(grep -qF 'GB-538: prepared_x has prepared transactions' "$LOG" && echo yes)"
check "no schema version was installed" "" "$(sql prepared_x "SELECT to_regclass('public.schema_migrations')")"
sql prepared_x "ROLLBACK PREPARED 'goat_t_px'" >/dev/null
running
ok_play -e portal_db_name=prepared_x
same_catalog "once it is rolled back the registry gets the schema" prepared_x
sql postgres "CREATE DATABASE other_pub" >/dev/null
sql other_pub "ALTER SCHEMA public OWNER TO postgres" >/dev/null
refused "a public schema that belongs to another role" "ALTER SCHEMA public OWNER TO pg_database_owner" -e portal_db_name=other_pub

echo "an install that leaves a function without a pinned search_path"
# A build whose schema left one function resolving names through the caller's
# search_path (schema version 18 pins every one), owned as the rest are: the
# installer's check after the install refuses it, naming the function.
cat > "$WORK/unpinned-portal" <<'SH'
#!/usr/bin/env bash
"$UNPINNED_REAL" "$@" || exit
case " $* " in *" --schema-version "*) exit 0 ;; esac
echo "CREATE FUNCTION public.goat_t_unpinned() RETURNS integer LANGUAGE sql AS 'SELECT 1';"
echo "ALTER FUNCTION public.goat_t_unpinned() OWNER TO portal_registry_owner;"
SH
chmod +x "$WORK/unpinned-portal"
export UNPINNED_REAL="$SCHEMA_TEST_PORTAL_BIN"
SCHEMA_TEST_PORTAL_BIN="$WORK/unpinned-portal" \
  refused "the install is refused, naming the function" "function public.goat_t_unpinned does not end its search_path in pg_temp" -e portal_db_name=unpinned_x
check "that refusal carries its code" "yes" "$(grep -qF 'GB-538: after the install, in unpinned_x' "$LOG" && echo yes)"

echo "removing the kept database"
refused "the live database is not removed" "is not a kept registry database" -e portal_db_name=legacy -e portal_registry_remove_kept=legacy
check "the live database is still there" "1" "$(exists legacy)"
ok_play -e portal_db_name=legacy -e "portal_registry_remove_kept=$KEPT"
check "the kept database is removed by its exact name" "0" "$(exists "$KEPT")"
ok_play -e portal_db_name=legacy -e "portal_registry_remove_kept=$KEPT"
check "naming it again once it is gone is a note" "yes" "$(grep -qF "$KEPT is not there" "$LOG" && echo yes)"
check "and changes nothing" "changed=0" "$(changed)"
exit "$fail"
