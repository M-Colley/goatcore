#!/usr/bin/env bash
# shellcheck disable=SC2034  # PFX, NET, PW are read by ../spock/tests/lib/two-site.sh
# sever-list.sql, run at site a as the hub, lists exactly the rows whose
# current version site b's node committed since a stated time, through real
# Spock apply (ADR 1205 D11).
#
# Two postgres-spock sites replicate netbird (nodes site_a, site_b) and kratos
# (nodes site_a_kratos, site_b_kratos, as ory-narrow-repset names them) both
# ways. Before the time T, site b inserts a row and site a inserts two; after
# T, site b inserts a row, updates one of site a's, and inserts into a keyless
# insert-only table, and site a inserts rows of its own. The list taken at
# site a for site_b since T must hold site b's three later rows in netbird and
# its later row in kratos, and nothing else: not site b's earlier row, not
# site a's own rows. The list for a name that is only a prefix of a node
# ("site") finds no node. A since that is not a time stops the read. Every
# database's output parses with ops/scripts/sever-list.py as read whole.
#
# Substrate: Linux Docker only (CI). Two bidirectional Spock nodes on macOS
# Docker Desktop wedge the daemon.
#
#   IMAGE=postgres-spock:smoke ./test-two-site.sh

set -euo pipefail
cd "$(dirname "$0")"

IMAGE="${IMAGE:?set IMAGE to a postgres-spock image}"
PFX="sl"
NET="sever-list-net"
PW="severlist"
REPO="$(cd ../../.. && pwd)"
SQL="$REPO/ops/postgres/sever-list/sever-list.sql"
# shellcheck source=../spock/tests/lib/two-site.sh
source ../spock/tests/lib/two-site.sh

cleanup() {
  [[ "${KEEP:-0}" == 1 ]] && { echo "KEEP=1, leaving $PFX-a $PFX-b running"; return; }
  ts_down
}
trap cleanup EXIT
cleanup

fail() { printf '::error::%b\n' "$*"; exit 1; }

# The list at site a, as ops/ansible/sever-list.yml reads it: the same psql
# flags and session settings, the SQL on stdin.
sever_list() { # sever_list <db> <node> <since>
  docker exec -i -u postgres \
    -e 'PGOPTIONS=-c default_transaction_read_only=on -c search_path=pg_catalog,pg_temp -c restrict_nonsystem_relation_kind=view,foreign-table -c standard_conforming_strings=on -c role=none' \
    "$PFX-a" psql -X -At "-F$(printf '\t')" -v ON_ERROR_STOP=1 -d "$1" -v "node=$2" -v "since=$3" -f - < "$SQL"
}

# The parsed list: "<table> <key JSON>" per row, sorted; fails unless read whole.
parsed() { # parsed <db> <output file>
  python3 -I - "$REPO/ops/scripts/sever-list.py" "$1" "$2" <<'PY'
import importlib.util, json, sys
spec = importlib.util.spec_from_file_location("sever_list", sys.argv[1])
sl = importlib.util.module_from_spec(spec)
sys.modules["sever_list"] = sl  # dataclasses look the module up here
spec.loader.exec_module(sl)
d = sl.parse_db(sys.argv[2], 0, open(sys.argv[3]).read(), "")
if not d.read:
    sys.exit(f"{sys.argv[2]}: not read whole: {d.error}")
print("nonode" if d.nonode else "node")
for r in sorted(d.rows, key=lambda r: (r["table"], json.dumps(r["key"], sort_keys=True))):
    print(r["table"], json.dumps(r["key"], sort_keys=True))
PY
}

wait_rows() { # wait_rows <site> <db> <sql returning t when done> <what>
  for _ in $(seq 1 30); do
    [[ "$(q "$1" "$2" "$3")" == t ]] && return 0
    sleep 1
  done
  fail "$4 never reached site $1"
}

echo "== bring up two sites"
ts_up
got="$(q a postgres "SHOW track_commit_timestamp;")"
[[ "$got" == on ]] || fail "track_commit_timestamp is '$got' at site a; the list reads commit origins"
for s in a b; do
  for db in netbird kratos; do q "$s" "$db" "CREATE EXTENSION IF NOT EXISTS spock;"; done
  q "$s" netbird "CREATE TABLE peers (id text PRIMARY KEY, v text);"
  q "$s" netbird "CREATE TABLE events (v text);"
  q "$s" kratos "CREATE TABLE identities (id int PRIMARY KEY, v text);"
done

echo "== netbird: nodes site_a, site_b; peers in default, the keyless events in an insert-only set"
ts_node_create netbird
for s in a b; do
  q "$s" netbird "SELECT spock.repset_create('insert_only', true, false, false, false);" >/dev/null
  q "$s" netbird "SELECT spock.repset_add_table('default', 'peers');" >/dev/null
  q "$s" netbird "SELECT spock.repset_add_table('insert_only', 'events');" >/dev/null
done
ts_sub_create netbird default insert_only

echo "== kratos: nodes site_a_kratos, site_b_kratos"
for s in a b; do
  q "$s" kratos "SELECT spock.node_create('site_${s}_kratos', 'host=$PFX-$s dbname=kratos user=replicator password=$PW');" >/dev/null
  q "$s" kratos "SELECT spock.repset_add_table('default', 'identities');" >/dev/null
done
ts_sub_create kratos default
ts_wait_replicating netbird kratos

echo "== before T: site b inserts b-old, site a inserts a1 and a2"
q b netbird "INSERT INTO peers VALUES ('b-old', 'b');"
q a netbird "INSERT INTO peers VALUES ('a1', 'a'), ('a2', 'a');"
q b kratos "INSERT INTO identities VALUES (1, 'b-old');"
wait_rows a netbird "SELECT count(*) = 3 FROM peers;" "b-old"
wait_rows b netbird "SELECT count(*) = 3 FROM peers;" "a1 and a2"
wait_rows a kratos "SELECT count(*) = 1 FROM identities;" "kratos row 1"
sleep 1
T="$(q a postgres "SELECT clock_timestamp()::text;")"
echo "  T=$T"
sleep 1

echo "== after T: site b inserts b-new, updates a2, logs an event; then site a inserts a3 and an event"
q b netbird "INSERT INTO peers VALUES ('b-new', 'b');"
q b netbird "UPDATE peers SET v = 'b' WHERE id = 'a2';"
q b netbird "INSERT INTO events VALUES ('by b');"
q b kratos "INSERT INTO identities VALUES (10, 'b-new');"
# Site b's writes land first, so its event is the first row of site a's events: ctid (0,1).
wait_rows a netbird "SELECT count(*) = 4 AND bool_and(v = 'b') FILTER (WHERE id = 'a2') FROM peers;" "b-new and the update of a2"
wait_rows a netbird "SELECT count(*) = 1 FROM events;" "the event by b"
wait_rows a kratos "SELECT count(*) = 2 FROM identities;" "kratos row 10"
q a netbird "INSERT INTO peers VALUES ('a3', 'a');"
q a netbird "INSERT INTO events VALUES ('by a');"
q a kratos "INSERT INTO identities VALUES (20, 'a');"

OUT="$(mktemp -d)"
trap 'rm -rf "$OUT"; cleanup' EXIT

echo "== the list at site a for site_b since T"
sever_list netbird site_b "$T" > "$OUT/netbird"
sever_list kratos site_b "$T" > "$OUT/kratos"
want_netbird="$(printf '%s\n' node \
  'public.events {"ctid": "(0,1)"}' \
  'public.peers {"id": "a2"}' \
  'public.peers {"id": "b-new"}')"
got="$(parsed netbird "$OUT/netbird")"
[[ "$got" == "$want_netbird" ]] || { cat "$OUT/netbird"; fail "netbird list:\n$got\nwant:\n$want_netbird"; }
got="$(parsed kratos "$OUT/kratos")"
[[ "$got" == "$(printf '%s\n' node 'public.identities {"id": 10}')" ]] || { cat "$OUT/kratos"; fail "kratos list:\n$got"; }
echo "  netbird: events (0,1), peers a2 and b-new; kratos: identities 10"

echo "== a prefix of a node's name is no node"
for db in netbird kratos; do
  sever_list "$db" site "$T" > "$OUT/prefix-$db"
  [[ "$(parsed "$db" "$OUT/prefix-$db")" == nonode ]] || { cat "$OUT/prefix-$db"; fail "$db: 'site' matched a node"; }
done
echo "  'site' finds no node in netbird or kratos"

echo "== a since that is not a time stops the read"
if sever_list netbird site_b "not a time" > "$OUT/bad" 2>&1; then
  cat "$OUT/bad"; fail "the read went on with a since that is not a time"
fi
grep -q '^done' "$OUT/bad" && fail "the read printed its done line after a bad since"
echo "  stopped, no done line"

echo "PASS sever-list two-site"
