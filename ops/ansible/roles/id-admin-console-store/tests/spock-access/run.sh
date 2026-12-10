#!/usr/bin/env bash
# id-admin-console-store on a goat_admin that Spock replicates
# (admin_stores_shared_database and spock_mesh_databases naming goat_admin),
# against the postgres-spock image, with the console itself started on it and
# restarted, and a second database subscribed to it as the replicator. Uses
# the shared-database test's playbook and stand-in docker. The rule under test
# is least privilege: PUBLIC has no EXECUTE on spock functions in goat_admin,
# and each login holds only the spock privileges it uses. It checks that:
#   - on a new host whose goat_admin has no spock extension yet (the image's
#     first boot makes it without one), the role makes the extension; PUBLIC
#     has EXECUTE on no spock routine; id_console has USAGE on schema spock,
#     SELECT on spock.replication_set_table and EXECUTE on
#     spock.sub_show_status, and no other spock privilege checked here
#     (spock.node_drop, spock.repset_drop, the procedure
#     spock.wait_for_sync_event, spock.node, spock.subscription); the
#     replicator has EXECUTE on every spock routine; a second run changes
#     nothing;
#   - the console starts, and after goat_admin is a Spock node with the
#     console's tables in a replication set (as spock-mesh-peering leaves it)
#     it restarts and opens both stores; id_console's calls to
#     spock.node_drop and spock.repset_drop and its CALL of
#     spock.wait_for_sync_event are refused; Spock's event and
#     truncate triggers fire in its session (a table it makes, writes,
#     truncates and drops while in a replication set);
#   - a database subscribed to goat_admin as the replicator receives a row
#     written in goat_admin, and goat_admin's own subscription to it
#     replicates; with that subscription replicating, the org registry's
#     replication check (orgs_subscriptions_not_replicating, the one function
#     in goat_admin that calls a spock function) reads 0 as id_console, which
#     holds no SELECT on spock.subscription;
#   - with the observability role's grants (its task text, run for
#     goat_admin), postgres-exporter's login holds EXECUTE on
#     spock.sub_show_status and no other spock routine, and the exporter's
#     spock_subscription_lag and spock_mesh_subscriptions queries read
#     goat_admin's subscription as replicating; without that grant the query
#     is refused; a store role run after it leaves the grant in place;
#   - on a goatnet deployed before this role set the spock privileges
#     (PUBLIC EXECUTE, no grant to id_console) the restart fails with
#     "permission denied for schema spock"; a routine run of the role (no
#     superuser password) sets them, the console restarts and opens both
#     stores, and the subscription still receives rows.
set -u
cd "$(dirname "$0")" || exit 1
DOCKER="${DOCKER:-$(command -v docker)}" || { echo "SKIP: no docker"; exit 0; }
command -v ansible-playbook >/dev/null || { echo "SKIP: no ansible-playbook"; exit 0; }
command -v go >/dev/null || { echo "SKIP: no go"; exit 0; }
IMAGE="${SPOCK_ACCESS_TEST_IMAGE:-postgres-spock:psql-search-path}"
"$DOCKER" image inspect "$IMAGE" >/dev/null 2>&1 ||
  { echo "SKIP: no $IMAGE image (ops/postgres/spock/ci-image.sh ensure $IMAGE makes it)"; exit 0; }
SHARED="$(cd ../shared-database && pwd)"
OPS="$(cd ../../../../.. && pwd)"
WORK="$(mktemp -d)" || exit 1
PG="console-spock-access-test-$$"
CON="console-spock-access-console-$$"
export SHARED_TEST_DOCKER="$DOCKER" SHARED_TEST_PG="$PG"
export SHARED_TEST_IMAGE_LABELS='{"goat.id-console.store":"postgres"}'
export SHARED_TEST_MARKER="$WORK/STORE"
export PATH="$SHARED/bin:$PATH" ANSIBLE_LOCALHOST_WARNING=False ANSIBLE_INVENTORY_UNPARSED_WARNING=False
ANSIBLE_ROLES_PATH="$(cd ../../.. && pwd)"; export ANSIBLE_ROLES_PATH
trap '"$DOCKER" rm -f "$CON" "$PG" >/dev/null 2>&1; rm -rf "$WORK"' EXIT

(cd "$OPS/goat-id-console" && CGO_ENABLED=0 go build -o "$WORK/console" ./cmd/console) || { echo "FAIL: the console does not build"; exit 1; }
"$DOCKER" run -d --name "$PG" -e POSTGRES_PASSWORD=console-spock-access-test "$IMAGE" \
  postgres -c config_file=/etc/postgresql/postgresql.conf >/dev/null || exit 1
for _ in $(seq 90); do "$DOCKER" exec "$PG" pg_isready -h 127.0.0.1 -U postgres >/dev/null 2>&1 && break; sleep 1; done
"$DOCKER" exec "$PG" pg_isready -h 127.0.0.1 -U postgres >/dev/null 2>&1 ||
  { echo "FAIL: Postgres did not start"; "$DOCKER" logs "$PG" 2>&1 | tail -n 20; exit 1; }
sql() { # sql <database> <statement> [role] [search_path]
  "$DOCKER" exec -i ${4:+-e "PGOPTIONS=-c search_path=$4"} "$PG" psql -U "${3:-postgres}" -d "$1" -tAXq -v ON_ERROR_STOP=1 -c "$2" 2>&1
}

fail=0
check() { # check <name> <want> <got>
  if [[ "$3" == "$2" ]]; then echo "  ok   $1"; else echo "  FAIL $1: got [$3], want [$2]"; fail=1; fi
}
LOG="$WORK/play.log"
play() { ansible-playbook -i localhost, "$SHARED/playbook.yml" "$@" > "$LOG" 2>&1; }
ok_play() { play "$@" || { sed -n '1,200p' "$LOG"; fail=1; }; }
changed() {
  local c; c="$(grep -Eo 'changed=[0-9]+' "$LOG" | tail -1)"
  [[ "$c" == changed=0 ]] || c="$c ($(grep -B3 '^changed:' "$LOG" | grep '^TASK' | tr '\n' ' '))"
  echo "$c"
}
printf 'postgres\n' > "$SHARED_TEST_MARKER"
REPL=(-e admin_stores_shared_database=true -e admin_stores_database=goat_admin
      -e '{"spock_mesh_databases": [{"name": "goat_admin", "replication_sets": ["goat_admin"]}]}')
SUPER=(-e postgres_superuser_password=console-spock-access-test)
sql postgres "CREATE ROLE replicator WITH REPLICATION LOGIN PASSWORD 'replicator-test'" >/dev/null || exit 1
fn() { # fn <role> <function signature>: whether role has EXECUTE on it
  sql goat_admin "SELECT has_function_privilege('$1', '$2', 'EXECUTE')"
}
public_execute() { # spock routines PUBLIC may execute
  sql goat_admin "SELECT count(*) FROM pg_proc p WHERE p.pronamespace = 'spock'::regnamespace
                    AND (p.proacl IS NULL OR EXISTS (SELECT 1 FROM aclexplode(p.proacl) a WHERE a.grantee = 0 AND a.privilege_type = 'EXECUTE'))"
}
grants() {
  sql goat_admin "SELECT has_schema_privilege('id_console', 'spock', 'USAGE')::text || '|'
                  || has_table_privilege('id_console', 'spock.replication_set_table', 'SELECT')::text || '|'
                  || has_function_privilege('id_console', 'spock.sub_show_status(name)', 'EXECUTE')::text"
}
refused() { # refused <output>: "refused" when it is a permission error
  [[ "$1" == *"permission denied for function"* || "$1" == *"permission denied for procedure"* ]] && echo refused || echo "$1"
}
step() { # step <what> <sql args...>: a setup statement; a failure is reported with its output
  local what="$1" out; shift
  out="$(sql "$@")" || { echo "  FAIL $what: $out"; fail=1; }
}
peer_rows() { sql goat_admin_peer "SELECT count(*) FROM probe.rows"; }
wait_rows() { # wait_rows <count>: until the peer holds that many probe rows
  local n
  for _ in $(seq 60); do n="$(peer_rows)"; [[ "$n" == "$1" ]] && break; sleep 1; done
  echo "$n"
}

# The console, as the id-admin-console role runs it: its login, goat_admin,
# one schema per store, this site in a goatnet whose hub it is.
dsn() { echo "postgres://id_console:shared-test@127.0.0.1:5432/goat_admin?sslmode=disable&search_path=$1"; }
"$DOCKER" create --name "$CON" --network "container:$PG" --entrypoint /console \
  -v "$WORK/console:/console:ro" -v "$OPS/permissions/group-permissions.yml:/perms.yml:ro" \
  -e PERMISSIONS_YAML_PATH=/perms.yml -e LISTEN_ADDR=127.0.0.1:18080 -e GOAT_SITE=site_a -e GOAT_HUB_SITE=site_a \
  -e "ONBOARD_DB_DSN=$(dsn id_console_onboard)" -e "ORG_DB_DSN=$(dsn id_console_orgs)" "$IMAGE" >/dev/null || exit 1
start() { # start or restart the console; prints "opened" once it opens both stores, else its fatal error
  local seen l
  seen="$("$DOCKER" logs "$CON" 2>&1 | wc -l)"
  "$DOCKER" restart "$CON" >/dev/null # starts it the first time
  for _ in $(seq 60); do
    l="$("$DOCKER" logs "$CON" 2>&1 | tail -n +"$((seen + 1))")"
    if grep -q '"msg":"org registry opened"' <<< "$l"; then echo opened; return; fi
    if grep -q '"msg":"fatal"' <<< "$l"; then grep '"msg":"fatal"' <<< "$l" | sed -n 's/.*"err":"\([^"]*\)".*/\1/p'; return; fi
    sleep 1
  done
  echo "neither opened nor failed in 60 s: $(tail -n 3 <<< "$l")"
}

echo "a new host whose goat_admin has no spock extension yet"
pre="$(sql postgres "SELECT count(*) FROM pg_database WHERE datname = 'goat_admin'")"
[[ "$pre" == 0 ]] || pre="$(sql goat_admin "SELECT count(*) FROM pg_extension WHERE extname = 'spock'")"
check "before the role runs, goat_admin (absent, or as the image's first boot makes it) has no spock extension" "0" "$pre"
ok_play "${SUPER[@]}" "${REPL[@]}"
check "the role makes the extension" "1" "$(sql goat_admin "SELECT count(*) FROM pg_extension WHERE extname = 'spock'")"
check "PUBLIC has EXECUTE on no spock routine" "0" "$(public_execute)"
check "id_console has USAGE on spock, SELECT on spock.replication_set_table, EXECUTE on spock.sub_show_status(name)" "true|true|true" "$(grants)"
check "id_console has no EXECUTE on spock.node_drop(name,boolean)" "f" "$(fn id_console 'spock.node_drop(name,boolean)')"
check "id_console has no EXECUTE on spock.repset_drop(name,boolean)" "f" "$(fn id_console 'spock.repset_drop(name,boolean)')"
check "id_console has no SELECT on spock.node or spock.subscription" "false|false" \
  "$(sql goat_admin "SELECT has_table_privilege('id_console', 'spock.node', 'SELECT')::text || '|' || has_table_privilege('id_console', 'spock.subscription', 'SELECT')::text")"
check "the replicator has EXECUTE on every spock routine" "0" \
  "$(sql goat_admin "SELECT count(*) FROM pg_proc p WHERE p.pronamespace = 'spock'::regnamespace AND NOT has_function_privilege('replicator', p.oid, 'EXECUTE')")"
check "PUBLIC has no EXECUTE on the spock procedure spock.wait_for_sync_event(oid,pg_lsn,integer,boolean)" "f" \
  "$(sql goat_admin "SELECT EXISTS (SELECT 1 FROM aclexplode((SELECT proacl FROM pg_proc WHERE oid = 'spock.wait_for_sync_event(oid,pg_lsn,integer,boolean)'::regprocedure)) a WHERE a.grantee = 0 AND a.privilege_type = 'EXECUTE')")"
check "id_console has no EXECUTE on spock.wait_for_sync_event(oid,pg_lsn,integer,boolean)" "f" "$(fn id_console 'spock.wait_for_sync_event(oid,pg_lsn,integer,boolean)')"
ok_play "${REPL[@]}"
check "a second, routine run changes nothing" "changed=0" "$(changed)"

echo "the console on it"
check "starts" "opened" "$(start)"
step "wiring goat_admin" goat_admin "SELECT spock.node_create(node_name := 'site_a', dsn := 'host=127.0.0.1 dbname=goat_admin user=replicator password=replicator-test');
  SELECT spock.repset_create('goat_admin');
  SELECT spock.repset_add_table('goat_admin', 'id_console_onboard.onboard_proposals');
  SELECT spock.repset_add_table('goat_admin', 'id_console_orgs.orgs')"
check "goat_admin wired: the console's lookup as its login finds the table replicated" "t" \
  "$(sql goat_admin "SELECT EXISTS (SELECT 1 FROM spock.replication_set_table WHERE set_reloid = to_regclass(quote_ident(current_schema()) || '.' || quote_ident('onboard_proposals')))" id_console id_console_onboard)"
check "restarts and opens both stores" "opened" "$(start)"
check "a call to spock.node_drop as id_console is refused" "refused" "$(refused "$(sql goat_admin "SELECT spock.node_drop('site_a', true)" id_console)")"
check "a call to spock.repset_drop as id_console is refused" "refused" "$(refused "$(sql goat_admin "SELECT spock.repset_drop('goat_admin', true)" id_console)")"
check "a CALL of spock.wait_for_sync_event as id_console is refused" "refused" \
  "$(refused "$(sql goat_admin "CALL spock.wait_for_sync_event(NULL, 0::oid, '0/0'::pg_lsn, 1, false)" id_console)")"
# Spock's event triggers (CREATE, DROP) and its truncate trigger on a
# replicated table fire in id_console's session.
check "id_console makes a table, writes, truncates and drops it while it is in a replication set" "0" \
  "$(sql goat_admin "CREATE TABLE id_console_onboard.spock_probe (id int PRIMARY KEY)" id_console >/dev/null
     sql goat_admin "SELECT spock.repset_add_table('goat_admin', 'id_console_onboard.spock_probe')" >/dev/null
     sql goat_admin "INSERT INTO id_console_onboard.spock_probe VALUES (1); TRUNCATE id_console_onboard.spock_probe;
                     SELECT count(*) FROM id_console_onboard.spock_probe" id_console
     sql goat_admin "SELECT spock.repset_remove_table('goat_admin', 'id_console_onboard.spock_probe')" >/dev/null
     sql goat_admin "DROP TABLE id_console_onboard.spock_probe" id_console)"
echo "a database subscribed to goat_admin as the replicator"
sql postgres "CREATE DATABASE goat_admin_peer" >/dev/null
# The replicator's grants as spock-mesh-peering's per-database step makes
# them (CONNECT, USAGE on schema spock, SELECT on its tables), in both.
sql postgres "GRANT CONNECT ON DATABASE goat_admin TO replicator" >/dev/null
sql goat_admin "GRANT USAGE ON SCHEMA spock TO replicator; GRANT SELECT ON ALL TABLES IN SCHEMA spock TO replicator" >/dev/null
# machine-provenance-guard's census reads spock.node as this login, with these
# grants and nothing more (ops/scripts/host-census-reconcile.py SPOCK_QUERY).
check "the replicator reads spock.node, as the census does" "site_a" \
  "$(sql goat_admin "$(python3 -c 'import re,sys; print(re.search(r"SPOCK_QUERY = \"([^\"]+)\"", open(sys.argv[1]).read()).group(1))' "$OPS/scripts/host-census-reconcile.py")" replicator)"
step "the probe table in goat_admin" goat_admin "CREATE SCHEMA probe; CREATE TABLE probe.rows (id int PRIMARY KEY);
  SELECT spock.repset_create('probe'); SELECT spock.repset_add_table('probe', 'probe.rows')"
step "the subscription" goat_admin_peer "CREATE EXTENSION spock; CREATE SCHEMA probe; CREATE TABLE probe.rows (id int PRIMARY KEY);
  GRANT USAGE ON SCHEMA spock TO replicator; GRANT SELECT ON ALL TABLES IN SCHEMA spock TO replicator;
  SELECT spock.node_create(node_name := 'site_b', dsn := 'host=127.0.0.1 dbname=goat_admin_peer user=postgres password=console-spock-access-test');
  SELECT spock.sub_create(subscription_name := 'sub_probe',
    provider_dsn := 'host=127.0.0.1 port=5432 dbname=goat_admin user=replicator password=replicator-test',
    replication_sets := ARRAY['probe'], synchronize_structure := false, synchronize_data := false)"
for _ in $(seq 60); do
  st="$(sql goat_admin_peer "SELECT status FROM spock.sub_show_status('sub_probe')")"
  [[ "$st" == replicating ]] && break; sleep 1
done
check "the subscription replicates" "replicating" "$st"
sql goat_admin "INSERT INTO probe.rows VALUES (1)" >/dev/null
check "a row written in goat_admin reaches it" "1" "$(wait_rows 1)"

echo "goat_admin subscribed to that database as the replicator"
step "the back table" goat_admin_peer "CREATE TABLE probe.back (id int PRIMARY KEY);
  SELECT spock.repset_create('probe_back'); SELECT spock.repset_add_table('probe_back', 'probe.back')"
step "the back subscription" goat_admin "CREATE TABLE probe.back (id int PRIMARY KEY);
  SELECT spock.sub_create(subscription_name := 'sub_back',
    provider_dsn := 'host=127.0.0.1 port=5432 dbname=goat_admin_peer user=replicator password=replicator-test',
    replication_sets := ARRAY['probe_back'], synchronize_structure := false, synchronize_data := false)"
for _ in $(seq 60); do
  st="$(sql goat_admin "SELECT status FROM spock.sub_show_status('sub_back')")"
  [[ "$st" == replicating ]] && break; sleep 1
done
check "goat_admin's subscription replicates" "replicating" "$st"
check "the org registry's replication check runs as id_console" "0" \
  "$(sql goat_admin "SELECT orgs_subscriptions_not_replicating()" id_console id_console_orgs)"

echo "postgres-exporter's subscription queries in goat_admin"
# The login with the observability role's grants: CONNECT, and its per-database
# spock grant run from the role's own task text for goat_admin.
obs_grant() {
  python3 - "$OPS/ansible/roles/observability/tasks/main.yml" <<'PY'
import sys, jinja2, yaml
task = [t for t in yaml.safe_load(open(sys.argv[1]))
        if t.get("name") == "Grant USAGE + SELECT on spock schema to 'monitoring' (best-effort)"][0]
print(jinja2.Template(task["ansible.builtin.command"]["argv"][-1]).render(pg_monitoring_role="monitoring", item="goat_admin"))
PY
}
exporter_query() { # the query the mgmt host's exporter runs for one metric
  python3 - "$OPS/compose/mgmt-host/monitoring/postgres-exporter-queries.yml" "$1" <<'PY'
import sys, yaml
print(yaml.safe_load(open(sys.argv[1]))[sys.argv[2]]["query"])
PY
}
step "the exporter's login" postgres "CREATE ROLE monitoring WITH LOGIN; GRANT pg_monitor TO monitoring"
step "the exporter's login may connect" postgres "GRANT CONNECT ON DATABASE goat_admin TO monitoring"
step "the observability role's spock grant" goat_admin "$(obs_grant)"
LAG="$(exporter_query spock_subscription_lag)"
MESH="$(exporter_query spock_mesh_subscriptions)"
check "the exporter's login has EXECUTE on spock.sub_show_status(name) in goat_admin" "t" "$(fn monitoring 'spock.sub_show_status(name)')"
check "and on no other spock routine" "1" \
  "$(sql goat_admin "SELECT count(*) FROM pg_proc p WHERE p.pronamespace = 'spock'::regnamespace AND has_function_privilege('monitoring', p.oid, 'EXECUTE')")"
check "spock_subscription_lag reads goat_admin's subscription as replicating" "goat_admin|sub_back|1" "$(sql goat_admin "$LAG" monitoring)"
check "spock_mesh_subscriptions counts it replicating" "1" "$(sql goat_admin "$MESH" monitoring | awk -F'|' '$1 == "goat_admin" {print $4}')"
sql goat_admin "REVOKE EXECUTE ON FUNCTION spock.sub_show_status(name) FROM monitoring" >/dev/null
check "without that grant spock_subscription_lag is refused" "refused" "$(refused "$(sql goat_admin "$LAG" monitoring)")"
step "the observability role's spock grant again" goat_admin "$(obs_grant)"
ok_play "${REPL[@]}"
check "the store role's revoke from PUBLIC leaves the exporter's grant" "t" "$(fn monitoring 'spock.sub_show_status(name)')"
check "and the series reads replicating" "goat_admin|sub_back|1" "$(sql goat_admin "$LAG" monitoring)"

echo "a goatnet deployed before the role set the spock privileges"
sql goat_admin "REVOKE EXECUTE ON FUNCTION spock.sub_show_status(name) FROM id_console;
  REVOKE SELECT ON spock.replication_set_table FROM id_console; REVOKE USAGE ON SCHEMA spock FROM id_console;
  GRANT EXECUTE ON ALL ROUTINES IN SCHEMA spock TO PUBLIC" >/dev/null
r="$(start)"
check "the restart fails on the Spock lookup" "denied" "$([[ "$r" == *"permission denied for schema spock"* ]] && echo denied || echo "$r")"
ok_play "${REPL[@]}"
check "a routine run of the role leaves PUBLIC EXECUTE on no spock routine" "0" "$(public_execute)"
check "and grants id_console what it uses" "true|true|true" "$(grants)"
check "the console restarts and opens both stores" "opened" "$(start)"
sql goat_admin "INSERT INTO probe.rows VALUES (2)" >/dev/null
check "the subscription still receives rows" "2" "$(wait_rows 2)"

if [[ $fail -ne 0 ]]; then echo "FAIL"; exit 1; fi
echo "PASS"
