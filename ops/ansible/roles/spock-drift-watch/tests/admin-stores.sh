#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# spock-drift-watch.sh against the two layouts of the admin stores (ADR 1296),
# on two throwaway postgres:16 containers that stand in for two peers.
#
#   old layout  (admin_stores_shared_database false): the portal registry is
#               the portal_registry database, tables in public, and the role
#               sets no SPOCK_DRIFT_APPLY_*. The metrics equal, line for line
#               (the run's timestamp and the HELP text aside), those of the
#               script as it was before schemas (BASE, default origin/main).
#   shared      (the flag true): goat_admin, one schema per store. A table
#               entry names its schema; SPOCK_DRIFT_APPLY_DB/SCHEMA name the
#               registry. Two stores each hold a goat_revocations, compared
#               apart; the series carry schema="...".
#   refused     a schema that is not a lowercase identifier: exit 1.
#
# Needs psql and jq on PATH and docker or podman (DOCKER). Exit 0 pass, 1 fail,
# 2 setup.
#   BASE=<git ref>   the script to compare the old layout with (default origin/main)
#   KEEP=1           leave the containers up
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../../../../.." && pwd)"
SCRIPT="$HERE/../files/spock-drift-watch.sh"
DOCKER="${DOCKER:-docker}"
BASE="${BASE:-origin/main}"
PFX="dwadmin-$$"
PW="test-only-$$"
WORK="$(mktemp -d)"
ok=1
cleanup() {
  [[ "${KEEP:-}" == 1 ]] || "$DOCKER" rm -f "$PFX-a" "$PFX-b" >/dev/null 2>&1 || true
  rm -rf "$WORK"
}
trap cleanup EXIT
pass() { echo "PASS  $1"; }
fail() { echo "FAIL  $1"; ok=0; }

port() { "$DOCKER" port "$PFX-$1" 5432/tcp | head -1 | sed 's/.*://'; }
q() { # q <peer a|b> <database> <sql>
  local p="$PORT_A"
  [[ "$1" == b ]] && p="$PORT_B"
  PGPASSWORD="$PW" psql -X -q -v ON_ERROR_STOP=1 -h 127.0.0.1 -p "$p" -U postgres -d "$2" -c "$3" >/dev/null
}

for s in a b; do
  "$DOCKER" run -d --name "$PFX-$s" -e POSTGRES_PASSWORD="$PW" -p 127.0.0.1::5432 postgres:16 >/dev/null
done
PORT_A="$(port a)"
PORT_B="$(port b)"
[[ "$PORT_A" =~ ^[0-9]+$ && "$PORT_B" =~ ^[0-9]+$ ]] || { echo "SETUP  no host port for a peer" >&2; exit 2; }
for s in a b; do
  up=0
  for _ in $(seq 1 60); do q "$s" postgres "SELECT 1" 2>/dev/null && { up=1; break; }; sleep 1; done
  [[ "$up" == 1 ]] || { echo "SETUP  $PFX-$s did not accept connections" >&2; exit 2; }
done

# The same rows at both peers except where a case says so. `watcher` is the
# drift-watch login: neither a superuser nor a member of one.
store_tables() { # store_tables <schema>: the DDL of one store's watched tables
  cat <<SQL
CREATE TABLE $1.topics (id int PRIMARY KEY, name text);
CREATE TABLE $1.goat_revocations (id int PRIMARY KEY, kind text);
CREATE TABLE $1.portal_apply_refused (id int PRIMARY KEY, committed_at timestamptz);
SQL
}
for s in a b; do
  q "$s" postgres "CREATE ROLE watcher LOGIN PASSWORD '$PW'"
  q "$s" postgres "CREATE DATABASE portal_registry"
  q "$s" postgres "CREATE DATABASE goat_admin"
  q "$s" portal_registry "$(store_tables public)
    INSERT INTO topics VALUES (1, 'one'), (2, 'two');
    INSERT INTO goat_revocations VALUES (1, 'portal');
    GRANT SELECT ON ALL TABLES IN SCHEMA public TO watcher;"
  q "$s" goat_admin "CREATE SCHEMA portal_registry; CREATE SCHEMA id_console_onboard;
    $(store_tables portal_registry)
    CREATE TABLE id_console_onboard.goat_revocations (id int PRIMARY KEY, kind text);
    INSERT INTO portal_registry.topics VALUES (1, 'one'), (2, 'two');
    INSERT INTO portal_registry.goat_revocations VALUES (1, 'portal');
    INSERT INTO id_console_onboard.goat_revocations VALUES (1, 'console');
    GRANT USAGE ON SCHEMA portal_registry, id_console_onboard TO watcher;
    GRANT SELECT ON ALL TABLES IN SCHEMA portal_registry, id_console_onboard TO watcher;"
done
# Spock's conflict log at peer a, as far as drift-watch reads it: relname is
# <schema>.<table>. In goat_admin two stores' goat_revocations lost rows apart.
resolutions() { # resolutions <values>
  echo "CREATE SCHEMA spock; CREATE TABLE spock.resolutions (relname text, conflict_type text,
    local_tuple text, remote_tuple text); GRANT USAGE ON SCHEMA spock TO watcher;
    GRANT SELECT ON spock.resolutions TO watcher; INSERT INTO spock.resolutions VALUES $1;"
}
q a portal_registry "$(resolutions "('public.topics', 'update_update', 'x', 'y'),
  ('public.goat_revocations', 'insert_exists', 'x', 'x')")"
q a goat_admin "$(resolutions "('portal_registry.goat_revocations', 'update_update', 'x', 'y'),
  ('portal_registry.goat_revocations', 'insert_exists', 'x', 'z'),
  ('id_console_onboard.goat_revocations', 'update_update', 'x', 'y'),
  ('portal_registry.topics', 'update_update', 'x', 'x')")"
# Peer a differs: one more revocation in the portal store, two refused applies.
q a portal_registry "INSERT INTO goat_revocations VALUES (2, 'portal');
  INSERT INTO portal_apply_refused VALUES (1, to_timestamp(1700000000)), (2, to_timestamp(1700000100));"
q a goat_admin "INSERT INTO portal_registry.goat_revocations VALUES (2, 'portal');
  INSERT INTO portal_registry.portal_apply_refused VALUES (1, to_timestamp(1700000000)), (2, to_timestamp(1700000100));"

peers="$(jq -cn --arg pa "$PORT_A" --arg pb "$PORT_B" '[
  {name: "site_a", host: "127.0.0.1", port: ($pa | tonumber), dbname: "postgres", user: "watcher", password_env: "DW_PW"},
  {name: "site_b", host: "127.0.0.1", port: ($pb | tonumber), dbname: "postgres", user: "watcher", password_env: "DW_PW"}]')"
run() { # run <script> <name> <tables json> [extra env lines]: the metrics, timestamp dropped, sorted
  local env="$WORK/$2.env"
  { printf 'SPOCK_DRIFT_SITE=zagros-a\nSPOCK_DRIFT_TEXTFILE=%q\n' "$WORK/$2.prom"
    printf 'SPOCK_DRIFT_PEERS=%q\nSPOCK_DRIFT_TABLES=%q\nDW_PW=%q\n' "$peers" "$3" "$PW"
    printf '%s\n' "${@:4}"; } > "$env"
  local rc=0
  SPOCK_DRIFT_ENV_FILE="$env" bash "$1" >"$WORK/$2.out" 2>"$WORK/$2.err" || rc=$?
  echo "$rc" > "$WORK/$2.rc"
  [[ -f "$WORK/$2.prom" ]] && grep -v -e '^spock_ace_drift_watch_last_run_seconds' -e '^# HELP' "$WORK/$2.prom" | sort > "$WORK/$2.metrics" || : > "$WORK/$2.metrics"
}
has() { grep -qxF "$2" "$WORK/$1.metrics"; }

# Old layout: as the role renders it while admin_stores_shared_database is false.
old_tables='[{"db":"portal_registry","table":"topics"},{"db":"portal_registry","table":"goat_revocations"}]'
if ! git -C "$REPO" show "$BASE:ops/ansible/roles/spock-drift-watch/files/spock-drift-watch.sh" > "$WORK/base.sh"; then
  echo "SETUP  cannot read the script at $BASE (BASE=<a ref this checkout has>)" >&2
  exit 2
fi
run "$WORK/base.sh" base "$old_tables"
run "$SCRIPT" old "$old_tables" "SPOCK_DRIFT_APPLY_DB=portal_registry" "SPOCK_DRIFT_APPLY_SCHEMA=public"
run "$SCRIPT" old-unset "$old_tables"
if [[ "$(cat "$WORK/old.rc")" == 0 ]] && diff -u "$WORK/base.metrics" "$WORK/old.metrics" >&2 \
   && diff -u "$WORK/base.metrics" "$WORK/old-unset.metrics" >&2; then
  pass "old layout: the metrics equal $BASE's, with SPOCK_DRIFT_APPLY_* set to the old layout and unset"
else
  fail "old layout: the metrics differ from $BASE's (above), or the run failed: $(cat "$WORK/old.err")"
fi
if has old 'spock_apply_refused_rows{site="zagros-a",peer="site_a",db="portal_registry"} 2' \
   && has old 'spock_apply_refused_rows{site="zagros-a",peer="site_b",db="portal_registry"} 0' \
   && has old 'spock_ace_drift_rows{site="zagros-a",db="portal_registry",table_pair="site_a-vs-site_b/goat_revocations"} 1' \
   && has old 'spock_ace_drift_rows{site="zagros-a",db="portal_registry",table_pair="site_a-vs-site_b/topics"} 0' \
   && has old 'spock_ace_lww_lost_rows{site="zagros-a",peer="site_a",db="portal_registry",table="topics"} 1' \
   && has old 'spock_ace_lww_lost_rows{site="zagros-a",peer="site_a",db="portal_registry",table="goat_revocations"} 0'; then
  pass "old layout: the apply log counted per peer, the differing table found, the lost row counted"
else
  fail "old layout: $(cat "$WORK/old.metrics")"
fi

# Shared: as the role renders it while the flag is true.
shared_tables='[{"db":"goat_admin","schema":"portal_registry","table":"topics"},
  {"db":"goat_admin","schema":"portal_registry","table":"goat_revocations"},
  {"db":"goat_admin","schema":"id_console_onboard","table":"goat_revocations"}]'
run "$SCRIPT" shared "$shared_tables" "SPOCK_DRIFT_APPLY_DB=goat_admin" "SPOCK_DRIFT_APPLY_SCHEMA=portal_registry"
if [[ "$(cat "$WORK/shared.rc")" == 0 ]] \
   && has shared 'spock_apply_check_installed{site="zagros-a",peer="site_a",db="goat_admin",schema="portal_registry"} 1' \
   && has shared 'spock_apply_refused_rows{site="zagros-a",peer="site_a",db="goat_admin",schema="portal_registry"} 2' \
   && has shared 'spock_apply_refused_last_commit_seconds{site="zagros-a",peer="site_a",db="goat_admin",schema="portal_registry"} 1700000100' \
   && has shared 'spock_apply_refused_rows{site="zagros-a",peer="site_b",db="goat_admin",schema="portal_registry"} 0'; then
  pass "shared: the apply log read from goat_admin's portal_registry schema, labelled with the schema"
else
  fail "shared: apply log: rc $(cat "$WORK/shared.rc"); $(cat "$WORK/shared.err"); $(grep apply "$WORK/shared.metrics")"
fi
if has shared 'spock_ace_drift_rows{site="zagros-a",db="goat_admin",table_pair="site_a-vs-site_b/goat_revocations",schema="portal_registry"} 1' \
   && has shared 'spock_ace_drift_rows{site="zagros-a",db="goat_admin",table_pair="site_a-vs-site_b/goat_revocations",schema="id_console_onboard"} 0' \
   && has shared 'spock_ace_drift_rows{site="zagros-a",db="goat_admin",table_pair="site_a-vs-site_b/topics",schema="portal_registry"} 0' \
   && has shared 'spock_ace_lww_lost_rows{site="zagros-a",peer="site_a",db="goat_admin",table="goat_revocations",schema="id_console_onboard"} 1' \
   && has shared 'spock_ace_lww_lost_rows{site="zagros-a",peer="site_a",db="goat_admin",table="goat_revocations",schema="portal_registry"} 2' \
   && has shared 'spock_ace_lww_lost_rows{site="zagros-a",peer="site_a",db="goat_admin",table="topics",schema="portal_registry"} 0' \
   && has shared 'spock_ace_lww_lost_rows{site="zagros-a",peer="site_b",db="goat_admin",table="goat_revocations",schema="portal_registry"} 0'; then
  pass "shared: two stores' goat_revocations compared apart, each series with its schema"
else
  fail "shared: drift: $(grep -E 'drift_rows|lww_lost_rows' "$WORK/shared.metrics")"
fi
# The registry's tables in the old database are not watched here: no apply
# series for the old database.
if ! grep -q 'db="portal_registry"' "$WORK/shared.metrics"; then
  pass "shared: nothing read from the old database"
else
  fail "shared: a series names the old database: $(grep 'db="portal_registry"' "$WORK/shared.metrics")"
fi

# Refused: a schema that is not a plain identifier never reaches SQL.
run "$SCRIPT" bad-apply "$shared_tables" "SPOCK_DRIFT_APPLY_DB=goat_admin" "SPOCK_DRIFT_APPLY_SCHEMA=Portal_Registry"
run "$SCRIPT" bad-table '[{"db":"goat_admin","schema":"Portal Registry","table":"topics"}]'
if [[ "$(cat "$WORK/bad-apply.rc")" == 1 && "$(cat "$WORK/bad-table.rc")" == 1 ]] \
   && grep -q "not a lowercase identifier" "$WORK/bad-apply.err" && grep -q "not a lowercase identifier" "$WORK/bad-table.err"; then
  pass "refused: a schema that is not a lowercase identifier exits 1 before any query"
else
  fail "refused: rc $(cat "$WORK/bad-apply.rc")/$(cat "$WORK/bad-table.rc")"
fi

[[ "$ok" == 1 ]] && { echo "all passed"; exit 0; }
exit 1
