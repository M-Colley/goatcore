#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# The change-journal role, run by change-journal-deploy.yml against a real
# PostgreSQL 16 + Spock container on this machine. Needs ansible-playbook and
# docker (DOCKER=podman works). No privilege: the ledger is written under a
# temporary directory and no systemd unit is installed (change_journal_timers
# false; the settle script is run by hand instead).
#
#   IMAGE=<postgres-spock image> ops/ansible/roles/change-journal/tests/run.sh
#
# IMAGE defaults to the fleet pin of postgres-spock (ops/pins/fleet-pins.yaml).
#
#  1  off by default: the play changes nothing and writes no ledger row
#  2  on: the journal is installed, named after the Spock node, tracks every
#     table Spock replicates except the credential tables, grants the reader
#     only what it needs, and the ledger row names the pin
#  3  a second run changes nothing
#  4  a write to a tracked table is journaled and settled; a write to a
#     credential table or a table Spock does not replicate is not
#  5  a table taken out of the replication set stops being journaled
#  6  a pin that is not the SQL's digest is refused, and nothing is installed
#  7  a database that holds identities is refused by name
#  8  cj_owner given to a login is refused
#  9  the "nothing owned by a login" check other roles run passes with the
#     journal installed
# 10  the release source: an archive with the pinned SQL installs; one whose
#     sha256 is not the one named is refused
# 11  absent removes the schema and every capture trigger; the rows stay; a
#     second absent changes nothing
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
ANS="$(cd "$HERE/../../.." && pwd)"
REPO="$(cd "$ANS/../.." && pwd)"
AP="${ANSIBLE_PLAYBOOK:-ansible-playbook}"
DOCKER="${DOCKER:-$(command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1 && echo docker || echo podman)}"
if [[ -z "${IMAGE:-}" ]]; then
  IMAGE="$(awk '/^  postgres-spock:/{f=1} f && /fleet:/{print; exit}' "$REPO/ops/pins/fleet-pins.yaml" | sed -E 's/.*fleet: *//; s/\{\{ *ghcr_org *\}\}/usareur-af/')"
fi
command -v "$AP" >/dev/null 2>&1 || { echo "[change-journal] FAIL: ansible-playbook not on PATH"; exit 1; }
# Modules run on the interpreter ansible-playbook itself runs on, which is one
# ansible supports, whatever python3 is first on PATH.
PY="$(head -n 1 "$(command -v "$AP")" | sed -E 's/^#! *//; s/ .*//')"
[[ -x "$PY" ]] || PY="$(command -v python3)"
C=cj-role-test-$$
W="$(mktemp -d)"
cleanup() { [[ "${KEEP:-0}" == 1 ]] || { "$DOCKER" rm -fv "$C" >/dev/null 2>&1; rm -rf "$W"; }; }
trap cleanup EXIT
fails=0
ok()  { echo "ok   $1"; }
bad() { echo "FAIL $1"; fails=$((fails+1)); }
q() { "$DOCKER" exec -u postgres "$C" psql -X -q -At -v ON_ERROR_STOP=1 -d "$1" -c "$2"; }

SQL="$REPO/ops/postgres/change-journal/sql/change_journal.sql"
PIN="change-journal@sha256:$(shasum -a 256 "$SQL" | cut -d' ' -f1)"

"$DOCKER" run -d --name "$C" -e POSTGRES_PASSWORD=t "$IMAGE" postgres -c config_file=/etc/postgresql/postgresql.conf >/dev/null
# The image's entrypoint runs a temporary server for its init scripts, with
# listen_addresses empty, then restarts: ready means the final server (one
# that listens) answered three times running, 2 s apart.
ready=0
for _ in $(seq 1 120); do
  la="$(q postgres "SELECT current_setting('listen_addresses')" 2>/dev/null)"
  if [[ -n "$la" ]]; then ready=$((ready+1)); [[ $ready -ge 3 ]] && break; else ready=0; fi
  sleep 2
done
[[ $ready -ge 3 ]] || { echo "[change-journal] FAIL: postgres did not start"; exit 1; }

# A site's netbird database: a Spock node and a replication set holding five
# tables, three of them credential tables; one more table outside the set.
q postgres "CREATE ROLE replicator LOGIN" >/dev/null
for db in netbird kratos netbird_b; do   # the image's init may have made some
  [[ "$(q postgres "SELECT count(*) FROM pg_database WHERE datname = '$db'")" == 1 ]] || q postgres "CREATE DATABASE $db" >/dev/null
done
q netbird "CREATE EXTENSION IF NOT EXISTS spock;
  SELECT spock.node_create(node_name := 'zagros_a', dsn := 'host=127.0.0.1 dbname=netbird user=postgres');
  CREATE TABLE peers (id text PRIMARY KEY, name text);
  CREATE TABLE groups (account_id text, id text, name text, PRIMARY KEY (account_id, id));
  CREATE TABLE personal_access_tokens (id text PRIMARY KEY, hashed_token text);
  CREATE TABLE setup_keys (id text PRIMARY KEY, key_secret text);
  CREATE TABLE user_invites (id text PRIMARY KEY, hashed_token text);
  CREATE TABLE local_only (id int PRIMARY KEY);
  SELECT spock.repset_create('netbird_mgmt');
  SELECT spock.repset_add_table('netbird_mgmt', t) FROM unnest(ARRAY['peers','groups','personal_access_tokens','setup_keys','user_invites']) t;" >/dev/null \
  || { echo "[change-journal] FAIL: could not build the fixture database"; exit 1; }

cat > "$W/inventory.ini" <<EOF
[zagros_hosts]
zagros-core-a ansible_connection=local
[zagros_hosts:vars]
ansible_python_interpreter=$PY
ansible_become=false
participates_in_spock=true
change_journal_docker=$DOCKER
change_journal_postgres_container=$C
change_journal_timers=false
change_journal_ref=$PIN
rollback_ledger_dir=$W/ledger
rollback_ledger_owner=$(id -un)
rollback_ledger_group=$(id -gn)
consistency_stamp_enabled=false
EOF

play() { ANSIBLE_ROLES_PATH="$ANS/roles" ANSIBLE_STDOUT_CALLBACK=default ANSIBLE_NOCOLOR=1 \
  "$AP" -i "$W/inventory.ini" "$ANS/change-journal-deploy.yml" -e target=zagros_hosts "$@" > "$W/play.log" 2>&1; }
# The change-journal tasks a run reported changed (the ledger's own rows aside).
changed() { awk '/^TASK \[/{t=$0} /^changed:/{print t}' "$W/play.log" | grep -c 'change-journal |' || true; }
cjschema() { q netbird "SELECT to_regnamespace('cj') IS NOT NULL"; }
settle() { CJ_DOCKER="$DOCKER" CJ_CONTAINER="$C" CJ_DATABASES=netbird "$ANS/roles/change-journal/files/change-journal-settle.sh" settle >/dev/null; }

# 1
if play && [[ "$(cjschema)" == f && ! -e "$W/ledger" ]]; then ok "1 off by default: nothing installed, no ledger row"
else bad "1 off by default changed something (schema cj: $(cjschema); ledger: $(ls "$W/ledger" 2>/dev/null))"; tail -20 "$W/play.log"; fi

# 2
if play -e change_journal_enabled=true; then
  tracked="$(q netbird "SELECT string_agg(cj.qname(relid), ',' ORDER BY 1) FROM cj.tracked")"
  always="$(q netbird "SELECT string_agg(c.relname, ',' ORDER BY 1) FROM pg_trigger g JOIN pg_class c ON c.oid = g.tgrelid WHERE g.tgname = 'cj_capture' AND g.tgenabled = 'A'")"
  origin="$(q netbird "SELECT cj.local_origin()")"
  reader="$(q netbird "SELECT has_function_privilege('replicator', 'cj.batch_since(bigint, integer)', 'EXECUTE')::text || has_function_privilege('replicator', 'cj.settle()', 'EXECUTE')::text || has_table_privilege('replicator', 'cj.journal', 'SELECT')::text")"
  digest="$(q netbird "SELECT v FROM cj.meta WHERE k = 'sql_sha256'")"
  ledger="$(tail -n 1 "$W/ledger/deploy-history.jsonl" 2>/dev/null)"
  [[ "$tracked" == "public.groups,public.peers" ]] && ok "2 tracks the replicated tables, not the credential tables" || bad "2 tracked: $tracked"
  [[ "$always" == "groups,peers" ]] && ok "2 each capture trigger is enabled always" || bad "2 triggers: $always"
  [[ "$origin" == zagros_a ]] && ok "2 the journal names this node after its Spock node" || bad "2 local origin: $origin"
  [[ "$reader" == truefalsefalse ]] && ok "2 the reader may read batches and nothing else" || bad "2 reader privileges: $reader"
  [[ "change-journal@sha256:$digest" == "$PIN" ]] && ok "2 the database records the digest it runs" || bad "2 digest: $digest"
  [[ "$ledger" == *"$PIN"* ]] && ok "2 the ledger row names the pin" || bad "2 ledger: $ledger"
else bad "2 the play failed"; tail -30 "$W/play.log"; fi

# 3
if play -e change_journal_enabled=true && [[ "$(changed)" == 0 ]]; then ok "3 a second run changes nothing"
else bad "3 a second run changed $(changed) task(s)"; grep -B1 '^changed:' "$W/play.log" | head -20; fi

# 4
q netbird "INSERT INTO peers VALUES ('p1', 'one'); INSERT INTO setup_keys VALUES ('k1', 's'); INSERT INTO local_only VALUES (1);" >/dev/null
settle
row="$(q netbird "SELECT relname || '|' || (seq IS NOT NULL) || '|' || origin FROM cj.journal ORDER BY relname")"
[[ "$row" == "public.peers|true|zagros_a" ]] && ok "4 a tracked write is journaled and settled; the others are not" || bad "4 journal holds: $row"

# 5
q netbird "SELECT spock.repset_remove_table('netbird_mgmt', 'groups')" >/dev/null
if play -e change_journal_enabled=true; then
  tracked="$(q netbird "SELECT string_agg(cj.qname(relid), ',' ORDER BY 1) FROM cj.tracked")"
  trig="$(q netbird "SELECT count(*) FROM pg_trigger WHERE tgname = 'cj_capture' AND tgrelid = 'groups'::regclass")"
  [[ "$tracked" == public.peers && "$trig" == 0 ]] && ok "5 a table out of the replication set is no longer journaled" || bad "5 tracked $tracked, trigger on groups $trig"
else bad "5 the play failed"; tail -20 "$W/play.log"; fi

# 6
q netbird_b "CREATE EXTENSION IF NOT EXISTS spock" >/dev/null
BAD="change-journal@sha256:$(printf '0%.0s' $(seq 1 64))"
if play -e change_journal_enabled=true -e change_journal_ref="$BAD" -e '{"change_journal_databases":["netbird_b"]}'; then bad "6 a wrong pin was installed"
elif grep -q "Nothing was installed" "$W/play.log" && [[ "$(q netbird_b "SELECT to_regnamespace('cj') IS NULL")" == t ]]; then ok "6 a pin that is not the SQL's digest is refused, nothing installed"
else bad "6 the refusal did not say why"; tail -15 "$W/play.log"; fi

# 7
if play -e change_journal_enabled=true -e '{"change_journal_databases":["kratos"]}'; then bad "7 kratos was journaled"
elif grep -q "hold identities, credentials" "$W/play.log" && [[ "$(q kratos "SELECT to_regnamespace('cj') IS NULL")" == t ]]; then ok "7 a database that holds identities is refused"
else bad "7 the refusal did not say why"; tail -15 "$W/play.log"; fi

# 8
q postgres "CREATE ROLE intruder LOGIN; GRANT cj_owner TO intruder" >/dev/null
if play -e change_journal_enabled=true; then bad "8 a run passed with cj_owner granted to a login"
elif grep -q "must have no members" "$W/play.log"; then ok "8 cj_owner granted to a login is refused"
else bad "8 the refusal did not say why"; tail -15 "$W/play.log"; fi
q postgres "REVOKE cj_owner FROM intruder; DROP ROLE intruder" >/dev/null

# 9 the query roles/spock-mesh-peering runs before it installs its guards
owned="$(q netbird "SELECT o.kind || ' ' || o.name || ' owned by ' || pg_get_userbyid(o.owner) FROM (SELECT c.relkind::text AS kind, n.nspname || '.' || c.relname AS name, c.relowner AS owner FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace UNION ALL SELECT 'schema', n.nspname::text, n.nspowner FROM pg_namespace n) o JOIN pg_roles r ON r.oid = o.owner WHERE NOT r.rolsuper AND r.rolname <> 'pg_database_owner' AND (r.rolcanlogin OR EXISTS (SELECT 1 FROM pg_auth_members m WHERE m.roleid = r.oid)) ORDER BY 1")"
[[ -z "$owned" ]] && ok "9 nothing in the database is owned by a login with the journal installed" || bad "9 owned by a login: $owned"
grep -c "r.rolcanlogin OR EXISTS (SELECT 1 FROM pg_auth_members m WHERE m.roleid = r.oid)" "$ANS/roles/spock-mesh-peering/tasks/per-database.yml" | grep -qx 1 \
  && ok "9 spock-mesh-peering runs that same check" || bad "9 spock-mesh-peering's check is not the one tested here"

# 10
mkdir -p "$W/rel"
tar -C "$REPO/ops/postgres/change-journal" -czf "$W/rel/cj.tar.gz" VERSION sql
VER="$(cat "$REPO/ops/postgres/change-journal/VERSION")"
SUM="$(shasum -a 256 "$W/rel/cj.tar.gz" | cut -d' ' -f1)"
q netbird_b "SELECT spock.node_create(node_name := 'zagros_b', dsn := 'host=127.0.0.1 dbname=netbird_b user=postgres'); CREATE TABLE peers (id text PRIMARY KEY); SELECT spock.repset_create('netbird_mgmt'); SELECT spock.repset_add_table('netbird_mgmt', 'peers');" >/dev/null
REL=(-e change_journal_enabled=true -e change_journal_source=release -e "change_journal_release_archive=$W/rel/cj.tar.gz" -e "change_journal_release_version=$VER" -e '{"change_journal_databases":["netbird_b"]}')
if play "${REL[@]}" -e "change_journal_release_sha256=$(printf 'f%.0s' $(seq 1 64))"; then bad "10 an archive with the wrong sha256 was installed"
elif [[ "$(q netbird_b "SELECT to_regnamespace('cj') IS NULL")" == t ]]; then ok "10 an archive whose sha256 is not the one named is refused"
else bad "10 something was installed from the wrong archive"; fi
if play "${REL[@]}" -e "change_journal_release_sha256=$SUM" && [[ "$(q netbird_b "SELECT string_agg(cj.qname(relid), ',') FROM cj.tracked")" == public.peers ]]; then
  ok "10 the release archive with the pinned SQL installs"
else bad "10 the release install failed"; tail -20 "$W/play.log"; fi

# 11
if play -e change_journal_state=absent; then
  left="$(q netbird "SELECT (to_regnamespace('cj') IS NULL)::text || (SELECT count(*) FROM pg_trigger WHERE tgname = 'cj_capture') || (SELECT count(*) FROM peers)")"
  [[ "$left" == true01 ]] && ok "11 absent removes the journal and its triggers; the rows stay" || bad "11 after absent: $left"
  if play -e change_journal_state=absent && [[ "$(changed)" == 0 ]]; then ok "11 a second absent changes nothing"; else bad "11 a second absent changed $(changed) task(s)"; fi
else bad "11 the absent play failed"; tail -20 "$W/play.log"; fi

if [[ "$fails" -ne 0 ]]; then echo "[change-journal] FAIL ($fails)"; exit 1; fi
echo "[change-journal] PASS"
