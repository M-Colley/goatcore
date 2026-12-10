#!/usr/bin/env bash
# shellcheck disable=SC2015  # ok and bad always return 0, so "A && ok || bad" is a true if-then-else
# SPDX-License-Identifier: Apache-2.0
#
# Test for merge.sh against a real PostgreSQL 16. Needs only docker or podman.
#   ops/postgres/admin-stores-merge/test.sh            (DOCKER=podman to use Podman)
#
# Cases:
#   1  three stores merge into one database, one schema each, every table verified;
#      sequences, foreign keys, indexes and owners carried
#   2  re-run of a finished merge: exit 0, nothing written
#   3  source written after the merge: exit 3, target unchanged
#   4  live client session in the source: exit 2 before any write
#   5  a failed earlier run's staging and scratch are dropped and the merge completes
#   5c-g objects owned by a login role refused before any row is read; no-login owner accepted
#   S2 connection limit held and restored; K a killed run's held limit restored by the next run; S4 login-controlled owners; S5 other schemas and large objects;
#   I  the store role's installer schema; T  triggers and rules by owner; V  verify-only and print-fingerprint;
#   Ve a table whose read fails fails the fingerprint; Vf each fingerprint line is <table> <rows> <md5>
#   6  missing source: exit 2
#   7  bad identifier: exit 2
#   8  rollback: dropping the schema leaves the source intact and a re-run restores it
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
MERGE="$HERE/../merge.sh"
DOCKER="${DOCKER:-docker}"; export DOCKER
IMAGE="${IMAGE:-docker.io/library/postgres:16}"
PG=asm-test-$$; export PG_CONTAINER=$PG
STATE_DIR=$(mktemp -d); export STATE_DIR
pass=0; failn=0
ok()  { echo "PASS  $1"; pass=$((pass+1)); }
bad() { echo "FAIL  $1"; failn=$((failn+1)); }
expect() { local label=$1 want=$2; shift 2; "$@" >/tmp/asm-$$.out 2>&1; local rc=$?
  if [[ $rc == "$want" ]]; then ok "$label"; else bad "$label (rc=$rc, want $want)"; sed 's/^/      /' /tmp/asm-$$.out | head -12; fi; }
q() { "$DOCKER" exec "$PG" psql -X -q -U postgres -d "$1" -v ON_ERROR_STOP=1 -tA -c "$2"; }
trap '"$DOCKER" rm -f "$PG" >/dev/null 2>&1; rm -f /tmp/asm-$$.out; rm -rf "$STATE_DIR"' EXIT

"$DOCKER" run -d --name "$PG" -e POSTGRES_HOST_AUTH_METHOD=trust "$IMAGE" >/dev/null
# Wait on TCP: the image's entrypoint first runs a temporary server for initdb
# that listens on the Unix socket only and then stops it, so a socket check can
# pass before the real server is up.
ready=0
for _ in $(seq 1 90); do
  "$DOCKER" exec "$PG" pg_isready -q -h 127.0.0.1 -p 5432 -U postgres 2>/dev/null && { ready=1; break; }
  sleep 1
done
if (( ready == 0 )); then echo "FAIL  $PG did not accept TCP connections within 90s"; "$DOCKER" logs --tail 30 "$PG" 2>&1; exit 1; fi

seed() { # seed <db> <owner>: tables with a sequence, a foreign key, an index and odd text
  q postgres "CREATE DATABASE $1" >/dev/null
  q "$1" "CREATE TABLE parent (id bigserial PRIMARY KEY, name text UNIQUE, made timestamptz DEFAULT now());
          CREATE TABLE child (id bigserial PRIMARY KEY, parent_id bigint REFERENCES parent(id) ON DELETE CASCADE, note text, data jsonb);
          CREATE INDEX child_note ON child (note);
          INSERT INTO parent (name) SELECT 'p' || g FROM generate_series(1, 50) g;
          INSERT INTO child (parent_id, note, data) SELECT 1 + g % 50, E'line\ttab ''quote'' \\\\ ' || g, jsonb_build_object('g', g) FROM generate_series(1, 300) g;
          ALTER TABLE parent OWNER TO $2; ALTER TABLE child OWNER TO $2;" >/dev/null
}
q postgres "CREATE ROLE portal LOGIN; CREATE ROLE id_console LOGIN" >/dev/null
seed portal_registry portal; seed id_console_onboard id_console; seed id_console_orgs id_console

# 1
okall=1
for s in portal_registry id_console_onboard id_console_orgs; do
  "$MERGE" "$s" "$s" >/tmp/asm-$$.out 2>&1 || { okall=0; sed 's/^/      /' /tmp/asm-$$.out; }
done
n=$(q goat_admin "SELECT count(*) FROM pg_namespace WHERE nspname IN ('portal_registry','id_console_onboard','id_console_orgs')")
rows=$(q goat_admin "SELECT (SELECT count(*) FROM portal_registry.child) + (SELECT count(*) FROM id_console_orgs.parent)")
nextid=$(q goat_admin "SELECT nextval('portal_registry.parent_id_seq')")
fk=$(q goat_admin "SELECT count(*) FROM pg_constraint WHERE contype='f' AND connamespace='portal_registry'::regnamespace")
idx=$(q goat_admin "SELECT count(*) FROM pg_indexes WHERE schemaname='id_console_onboard' AND indexname='child_note'")
own=$(q goat_admin "SELECT tableowner FROM pg_tables WHERE schemaname='portal_registry' AND tablename='child'")
if [[ $okall == 1 && $n == 3 && $rows == 350 && $nextid == 51 && $fk == 1 && $idx == 1 && $own == portal ]]; then
  ok "1 three stores merged; sequences, foreign keys, indexes, owners carried"
else bad "1 n=$n rows=$rows nextval=$nextid fk=$fk idx=$idx owner=$own"; fi

# 2
expect "2 re-run of a finished merge -> exit 0" 0 "$MERGE" portal_registry portal_registry
grep -q "already merged" /tmp/asm-$$.out && ok "2b re-run wrote nothing (reported already merged)" || bad "2b re-run did not report already merged"

# 3
q portal_registry "INSERT INTO parent (name) VALUES ('late')" >/dev/null
before=$(q goat_admin "SELECT count(*) FROM portal_registry.parent")
expect "3 source written after the merge -> exit 3" 3 "$MERGE" portal_registry portal_registry
after=$(q goat_admin "SELECT count(*) FROM portal_registry.parent")
[[ "$before" == "$after" ]] && ok "3b target unchanged ($after rows)" || bad "3b target changed $before -> $after"

# 4  a client session in the source
"$DOCKER" exec -d "$PG" psql -U postgres -d id_console_orgs -c "SELECT pg_sleep(30)" >/dev/null
sleep 2
q goat_admin "DROP SCHEMA id_console_orgs CASCADE" >/dev/null
expect "4 live session in the source -> exit 2" 2 "$MERGE" id_console_orgs id_console_orgs
[[ "$(q goat_admin "SELECT count(*) FROM pg_namespace WHERE nspname LIKE 'id_console_orgs%'")" == 0 ]] \
  && ok "4b nothing written while refused" || bad "4b something written while refused"
q postgres "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname='id_console_orgs' AND pid<>pg_backend_pid()" >/dev/null

# 5  leftovers of a failed run
q goat_admin "CREATE SCHEMA id_console_orgs__incoming; CREATE TABLE id_console_orgs__incoming.junk (x int)" >/dev/null
q postgres "CREATE DATABASE id_console_orgs__scratch" >/dev/null
expect "5 leftovers of a failed run are dropped and the merge completes" 0 "$MERGE" id_console_orgs id_console_orgs
[[ "$(q goat_admin "SELECT count(*) FROM pg_namespace WHERE nspname='id_console_orgs__incoming'")" == 0 \
   && "$(q postgres "SELECT count(*) FROM pg_database WHERE datname='id_console_orgs__scratch'")" == 0 ]] \
  && ok "5b no staging or scratch left behind" || bad "5b staging or scratch left behind"

# 5c objects owned by a login role are refused before any read of rows; a
# no-login owner is accepted; removing the object lets the merge run
q postgres "CREATE DATABASE planted" >/dev/null || bad "5c setup: cannot create planted"
q postgres "CREATE ROLE planted_owner NOLOGIN" >/dev/null || bad "5c setup: cannot create planted_owner"
q planted "CREATE TABLE t (id int PRIMARY KEY, v int); INSERT INTO t VALUES (1, 1);
           CREATE FUNCTION public.ok_check(int) RETURNS boolean LANGUAGE sql IMMUTABLE AS 'SELECT \$1 > 0';
           ALTER FUNCTION public.ok_check(int) OWNER TO portal;
           ALTER TABLE t ADD CONSTRAINT v_ok CHECK (public.ok_check(v));" >/dev/null
expect "5c a CHECK calling a login-owned function -> exit 2" 2 "$MERGE" planted planted
grep -q "constraint v_ok on public.t calls public.ok_check(integer)" /tmp/asm-$$.out && grep -q "function or procedure public.ok_check(integer)" /tmp/asm-$$.out \
  && ok "5d the refusal names the constraint and the function" || { bad "5d the refusal does not name both"; sed 's/^/      /' /tmp/asm-$$.out | head -8; }
[[ "$(q goat_admin "SELECT count(*) FROM pg_namespace WHERE nspname LIKE 'planted%'")" == 0 ]] && ok "5e nothing written" || bad "5e something written"
q planted "ALTER FUNCTION public.ok_check(int) OWNER TO planted_owner" >/dev/null
expect "5f the same function owned by a no-login role -> merged" 0 "$MERGE" planted planted
q goat_admin "DROP SCHEMA planted CASCADE" >/dev/null
q planted "ALTER TABLE t DROP CONSTRAINT v_ok; DROP FUNCTION public.ok_check(int)" >/dev/null
expect "5g with the object removed -> merged" 0 "$MERGE" planted planted

# S2  the source's connection limit is held during the run and restored after
limit=$(q postgres "SELECT datconnlimit FROM pg_database WHERE datname='id_console_onboard'")
[[ "$limit" == -1 ]] && ok "S2 connection limit restored after the merges (-1)" || bad "S2 connection limit left at $limit"

# K   a run killed while it held the source (kill -9, a reboot) left it at limit 0
#     with its previous limit recorded; the next run restores that limit
q postgres "CREATE DATABASE killed" >/dev/null && q killed "CREATE TABLE t (id int PRIMARY KEY)" >/dev/null
q postgres "ALTER DATABASE killed CONNECTION LIMIT 7" >/dev/null
printf '7\n' > "$STATE_DIR/hold.killed"; q postgres "ALTER DATABASE killed CONNECTION LIMIT 0" >/dev/null
expect "K the next run after an interrupted one -> merged" 0 "$MERGE" killed killed
[[ "$(q postgres "SELECT datconnlimit FROM pg_database WHERE datname='killed'")" == 7 && ! -f "$STATE_DIR/hold.killed" ]] \
  && ok "Kb the recorded limit (7) is back and the record is gone" || bad "Kb limit or record"
grep -q "left at 0 by an interrupted run" /tmp/asm-$$.out && ok "Kc the restore is reported" || bad "Kc"

# I   the portal store role's installer schema: owned by the bootstrap superuser it is
#     not copied (the role rebuilds it); owned by anyone else it is refused
q postgres "CREATE DATABASE inst" >/dev/null && q inst "CREATE TABLE t (id int PRIMARY KEY); CREATE SCHEMA goat_installer;
  CREATE TABLE goat_installer.hub (site text)" >/dev/null
expect "I goat_installer owned by the bootstrap superuser -> merged" 0 "$MERGE" inst inst
grep -q "goat_installer is not copied" /tmp/asm-$$.out && [[ "$(q goat_admin "SELECT count(*) FROM pg_namespace WHERE nspname='goat_installer'")" == 0 ]] \
  && ok "Ib not copied, and said so" || bad "Ib"
q goat_admin "DROP SCHEMA inst CASCADE" >/dev/null
q inst "ALTER SCHEMA goat_installer OWNER TO portal" >/dev/null
expect "Ic goat_installer owned by a login role -> exit 2" 2 "$MERGE" inst inst
grep -q "objects in schema goat_installer" /tmp/asm-$$.out && ok "Id named" || bad "Id"

# S4  a role that cannot log in, but that a login role can act as, is login-controlled
q postgres "CREATE DATABASE s4" >/dev/null || bad "S4 setup"
q postgres "CREATE ROLE s4_owner NOLOGIN; CREATE ROLE s4_member LOGIN; GRANT s4_owner TO s4_member" >/dev/null || bad "S4 roles"
q s4 "CREATE TABLE t (id int PRIMARY KEY); CREATE FUNCTION public.f() RETURNS int LANGUAGE sql AS 'SELECT 1';
      ALTER FUNCTION public.f() OWNER TO s4_owner" >/dev/null
expect "S4 a function owned by a role a login can act as -> exit 2" 2 "$MERGE" s4 s4
grep -q "function or procedure public.f()" /tmp/asm-$$.out && ok "S4b named" || bad "S4b not named"
q postgres "REVOKE s4_owner FROM s4_member" >/dev/null
expect "S4c the same owner with no login member -> merged" 0 "$MERGE" s4 s4

# S5  objects outside public, and large objects, are refused
q postgres "CREATE DATABASE s5" >/dev/null || bad "S5 setup"
q s5 "CREATE TABLE t (id int PRIMARY KEY); CREATE SCHEMA extra; CREATE TABLE extra.x (id int)" >/dev/null
expect "S5 a table in another schema -> exit 2" 2 "$MERGE" s5 s5
grep -q "objects in schema extra" /tmp/asm-$$.out && ok "S5b named" || bad "S5b not named"
q s5 "DROP SCHEMA extra CASCADE; SELECT lo_create(0)" >/dev/null
expect "S5c a large object -> exit 2" 2 "$MERGE" s5 s5
grep -q "large objects (1)" /tmp/asm-$$.out && ok "S5d named" || bad "S5d not named"

# T   triggers and rules: refused when login-controlled, accepted otherwise
q postgres "CREATE DATABASE trg" >/dev/null || bad "T setup"
q postgres "CREATE ROLE trg_owner NOLOGIN" >/dev/null
q trg "CREATE TABLE t (id int PRIMARY KEY, v int);
       CREATE FUNCTION public.tf() RETURNS trigger LANGUAGE plpgsql AS 'BEGIN RETURN NEW; END';
       CREATE TRIGGER t_tf BEFORE INSERT ON t FOR EACH ROW EXECUTE FUNCTION public.tf();
       ALTER TABLE t OWNER TO portal; ALTER FUNCTION public.tf() OWNER TO portal" >/dev/null
expect "T a trigger on a login-owned table -> exit 2" 2 "$MERGE" trg trg
grep -q "trigger t_tf on public.t" /tmp/asm-$$.out && ok "Tb named" || bad "Tb not named"
q trg "ALTER TABLE t OWNER TO trg_owner; ALTER FUNCTION public.tf() OWNER TO trg_owner" >/dev/null
expect "Tc the same trigger, table and function owned by a role that cannot log in -> merged" 0 "$MERGE" trg trg

# V   verify-only and print-fingerprint write nothing
expect "V verify-only on an equal schema -> exit 0" 0 "$MERGE" trg trg --verify-only
q goat_admin "INSERT INTO trg.t VALUES (99, 1)" >/dev/null
expect "Vb verify-only on a schema with a later write -> exit 3" 3 "$MERGE" trg trg --verify-only
q postgres "CREATE DATABASE vnone" >/dev/null && q vnone "CREATE TABLE t (id int PRIMARY KEY)" >/dev/null
expect "Vc verify-only with no such schema -> exit 6" 6 "$MERGE" vnone vnone --verify-only
fp1=$("$MERGE" trg trg --print-fingerprint 2>/dev/null); fp2=$("$MERGE" trg trg --print-fingerprint 2>/dev/null)
[[ -n "$fp1" && "$fp1" == "$fp2" ]] && ok "Vd print-fingerprint is stable" || bad "Vd fingerprint unstable or empty"
# Ve  fingerprint() alone, with a q whose per-table read fails: the function fails, not the line
( eval "$(sed -n '/^fingerprint() {/,/^}/p' "$MERGE")"
  # shellcheck disable=SC2317,SC2329  # called by the eval'd fingerprint()
  q() { case "$2" in *pg_class*) echo t1 ;; *) return 1 ;; esac; }
  fingerprint db public >/dev/null ) && bad "Ve a failed table read still gave a fingerprint" || ok "Ve a failed table read fails the fingerprint"
# Vf  each line is the table, its row count and the md5 of its rows (or - when empty), nothing else
bad_lines=$(printf '%s\n' "$fp1" | grep -Ev '^[A-Za-z_][A-Za-z0-9_]* [0-9]+ ([0-9a-f]{32}|-)$' || true)
[[ -z "$bad_lines" ]] && ok "Vf each fingerprint line is <table> <rows> <md5>" || bad "Vf fingerprint lines: $bad_lines"

# 6, 7
expect "6 missing source -> exit 2" 2 "$MERGE" no_such_db no_such_db
expect "7 bad identifier -> exit 2" 2 "$MERGE" "portal_registry; DROP" x

# 8  rollback is a drop; the source is untouched and a re-run restores
q goat_admin "DROP SCHEMA id_console_onboard CASCADE" >/dev/null
src_rows=$(q id_console_onboard "SELECT count(*) FROM child")
expect "8 after rollback, a re-run merges again" 0 "$MERGE" id_console_onboard id_console_onboard
[[ "$src_rows" == 300 && "$(q goat_admin "SELECT count(*) FROM id_console_onboard.child")" == 300 ]] \
  && ok "8b source intact through rollback; re-merge verified" || bad "8b src=$src_rows"

echo "admin-stores-merge: $pass passed, $failn failed"
(( failn == 0 ))
