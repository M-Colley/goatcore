#!/usr/bin/env bash
# shellcheck disable=SC2329  # cleanup runs from the EXIT trap; the predicates run through wait_for
# The rebuild of a site whose Spock slots were invalidated, on three
# postgres-spock containers (docs/operations/spock-site-rebuild.md).
#
# Three sites replicate three tables in a full mesh, as spock-mesh-peering
# wires them: nets, which every parent references (as every Kratos table
# references networks), parent, and child, with a foreign key to parent. Each
# site also has a table it does not replicate, sess, with a foreign key to
# parent (as Kratos's sessions reference identities). A is the founder, B and
# C join it. B holds 5 sess rows. B is taken off the network (docker network disconnect: it
# keeps running and takes its own writes, as a joiner site cut off from the
# others does). While B is away:
#   - B writes 10 parents and 10 children of its own: rows only B holds,
#     which the rebuild must not lose;
#   - B changes a row it had from A: the founder's version replaces it, and
#     B's is handed back for review;
#   - A deletes a parent (and its child) that B still holds: the rebuild must
#     not bring it back;
#   - A writes 20 parents and C writes 5, which B has not seen.
# A and B then each write WAL into a table they do not replicate until the slot
# A keeps for B, and B's slots for A and C, read wal_status = lost (the cap is
# CAP, 64MB by default, set on every site).
#
# B returns. The detector must name the three lost slots (GB-387). B is then
# rebuilt from A with spock-reseed.py's eight steps, as `goatbuilder join-node
# --reseed` runs them: the export step must refuse (GB-388) until the run
# accepts the export's digest, and the export must hold B's 20 rows to replay,
# its changed row and the row A deleted for review, and name sess (5 rows) as
# emptied by the truncate. nets, the same on A and B, must be left alone. C,
# whose subscription from B is lost too, is rebuilt next, from A, with B as a
# peer.
#
# Exit 0 when, at the end, the three sites hold the same rows in both tables
# (count and digest), B's 20 rows are on all three, A's deleted row is on none,
# the changed row reads A's version everywhere and is in B's hand-back file,
# nets holds its two rows everywhere (A wrote the second while B's copy was stopped), B's sess is empty, a write on each
# site reaches the other two, and the detector finds no lost slot on B or C;
# and when the copy ran as the replication role, which is not a superuser,
# through a copy role made on each side before the truncate and dropped at
# synced: no copy role is left on any site, a grant the role held before the
# rebuild is still held, a copy role left by a stopped run is dropped and
# named, and none is made at A while the role is a superuser there.
# Also: with an ENABLE ALWAYS or an ENABLE REPLICA trigger on a copied table,
# and with row-level security on one at B and then at A, B's reseed step
# refuses with GB-485 and empties nothing; a reseed step that stops after its
# truncate, with one table marked and the subscription from A still disabled,
# is resumed by the next run, which marks only the rest of the tables it
# truncated and does not truncate again, while A writes to nets meanwhile; run again after its truncate, the
# reseed step keeps the accepted export, and so does the export step; and no
# copy role is left on A or B once B's synced step has passed.
# 1 otherwise.
#
#   IMAGE      postgres-spock image built from ops/postgres/spock (required)
#   HELPER     ops/scripts/spock-reseed.py (default: the one in this checkout)
#   CAP        max_slot_wal_keep_size on every site (default 64MB)
#   OUT        a folder for the record (default: a new temporary folder):
#              events.txt, each step's output, the journals, export and
#              hand-back files, and each site's Postgres log
#   HARNESS_PFX / HARNESS_NET  container prefix and network name
#   KEEP=1     leave the containers up
#
# A run writes a few hundred megabytes of WAL on two containers and takes a
# few minutes. It is not in CI. Linux Docker only, as every multi-site test in
# this directory.

set -euo pipefail
cd "$(dirname "$0")"

IMAGE="${IMAGE:?set IMAGE to a postgres-spock image}"
HELPER="${HELPER:-$(cd ../../../../scripts && pwd)/spock-reseed.py}"
CAP="${CAP:-64MB}"
PFX="${HARNESS_PFX:-srb}"
NET="${HARNESS_NET:-site-rebuild-net}"
PW="partition"
DB=netbird
OUT="${OUT:-$(mktemp -d)}"
mkdir -p "$OUT/logs"
EV="$OUT/events.txt"
: > "$EV"
ev() { echo "$*" | tee -a "$EV"; }
now() { date -u +%Y-%m-%dT%H:%M:%SZ; }
SITES="a b c"

q() { # q <site> <db> <sql>
  docker exec "$PFX-$1" psql -U postgres -d "$2" -v ON_ERROR_STOP=1 -tAXq -c "$3"
}
psql_of() { echo "docker exec -i $PFX-$1 psql -U postgres"; }

down() {
  local s
  for s in $SITES; do docker rm -fv "$PFX-$s" >/dev/null 2>&1 || true; done
  docker network rm "$NET" >/dev/null 2>&1 || true
}
cleanup() {
  local s
  for s in $SITES; do docker logs "$PFX-$s" > "$OUT/logs/$s.log" 2>&1 || true; done
  if [[ "${KEEP:-0}" == 1 ]]; then echo "KEEP=1, leaving $PFX-a $PFX-b $PFX-c up"; return; fi
  down
}
trap cleanup EXIT
down

wait_ready() {
  for _ in $(seq 1 90); do
    docker exec "$1" pg_isready -h 127.0.0.1 -p 5432 -U postgres >/dev/null 2>&1 && return 0
    sleep 2
  done
  echo "FAIL: $1 never accepted a connection"; docker logs "$1" 2>&1 | tail -20; return 1
}

wait_for() { # wait_for <seconds> <description> <command...>: until the command succeeds
  local secs="$1" what="$2"
  shift 2
  for _ in $(seq 1 "$secs"); do
    "$@" >/dev/null 2>&1 && return 0
    sleep 1
  done
  ev "FAIL: $what, after ${secs}s"
  return 1
}

count_is() { [[ "$(q "$1" "$DB" "SELECT count(*) FROM $2;")" == "$3" ]]; }
sum_of() { q "$1" "$DB" "SELECT count(*) || ' ' || coalesce(md5(string_agg(md5(x::text), ',' ORDER BY md5(x::text))), '') FROM $2 x;"; }
same_everywhere() { # same_everywhere <table>
  local a b c
  a="$(sum_of a "$1")"; b="$(sum_of b "$1")"; c="$(sum_of c "$1")"
  [[ "$a" == "$b" && "$b" == "$c" ]]
}

# One helper step for a site. Its output goes to $OUT/<site>-<step>.txt and
# events.txt; the exit status is returned.
step() { # step <site> <step> [extra args...]
  local s="$1" st="$2" rc=0
  shift 2
  python3 "$HELPER" "$st" --node-psql "$(psql_of "$s")" --site-psql "$(psql_of a)" \
    --journal "$OUT/$s-journal.json" --wait 300 "$@" > "$OUT/$s-$st.txt" 2>&1 || rc=$?
  sed "s/^/  $s $st: /" "$OUT/$s-$st.txt" >> "$EV"
  ev "$s step $st: exit $rc"
  return "$rc"
}

ev "image $IMAGE ($(docker image inspect "$IMAGE" --format '{{.Id}}'))"
ev "helper $HELPER (sha256 $(sha256sum "$HELPER" | cut -d' ' -f1))"
ev "started $(now)"
docker network create "$NET" >/dev/null
for s in $SITES; do
  docker run -d --name "$PFX-$s" --network "$NET" -e POSTGRES_PASSWORD="$PW" "$IMAGE" \
    postgres -c config_file=/etc/postgresql/postgresql.conf -c cluster_name="site_$s" \
    -c max_slot_wal_keep_size="$CAP" -c max_wal_size="$CAP" -c min_wal_size=32MB >/dev/null
done
for s in $SITES; do wait_ready "$PFX-$s"; done
ev "max_slot_wal_keep_size = $(q a postgres "SHOW max_slot_wal_keep_size;") on every site"

for s in $SITES; do
  # The role as spock-mesh-peering creates it: REPLICATION LOGIN, not a
  # superuser, with that role's grants on the spock schema. The table copy of
  # the reseed step runs as this role.
  q "$s" postgres "CREATE ROLE replicator WITH REPLICATION LOGIN PASSWORD '$PW';"
  q "$s" "$DB" "GRANT USAGE ON SCHEMA spock TO replicator;
                GRANT SELECT ON ALL TABLES IN SCHEMA spock TO replicator;
                GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA spock TO replicator;"
  docker exec --user root "$PFX-$s" bash -c \
    "echo 'host all replicator 0.0.0.0/0 scram-sha-256' >> /etc/postgresql/pg_hba.conf"
  q "$s" postgres "SELECT pg_reload_conf();" >/dev/null
  # DDL is not replicated: every site creates the tables.
  q "$s" "$DB" "CREATE TABLE nets (id int PRIMARY KEY, v text NOT NULL);
                CREATE TABLE parent (id uuid PRIMARY KEY DEFAULT gen_random_uuid(), nid int NOT NULL DEFAULT 1 REFERENCES nets(id),
                                     site text NOT NULL, v text NOT NULL);
                CREATE TABLE child (id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
                                    parent_id uuid NOT NULL REFERENCES parent(id) ON DELETE CASCADE, v text NOT NULL);
                CREATE TABLE sess (id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
                                   parent_id uuid NOT NULL REFERENCES parent(id) ON DELETE CASCADE);
                CREATE TABLE load (id bigserial PRIMARY KEY, pad text NOT NULL);"
  q "$s" "$DB" "SELECT spock.node_create('site_$s', 'host=$PFX-$s dbname=$DB user=replicator password=$PW');" >/dev/null
  q "$s" "$DB" "SELECT spock.repset_add_table('default', 'nets'); SELECT spock.repset_add_table('default', 'parent');
                SELECT spock.repset_add_table('default', 'child');" >/dev/null
done
# A full mesh, as spock-mesh-peering wires it: no initial copy, no forwarded origins.
for sub in $SITES; do
  for prov in $SITES; do
    [[ "$sub" == "$prov" ]] && continue
    q "$sub" "$DB" "SELECT spock.sub_create(
        subscription_name := 'sub_${prov}_to_${sub}',
        provider_dsn      := 'host=$PFX-$prov dbname=$DB user=replicator password=$PW',
        replication_sets  := ARRAY['default'],
        synchronize_data  := false,
        forward_origins   := ARRAY[]::text[]);" >/dev/null
  done
done
replicating() { [[ "$(q "$1" "$DB" "SELECT count(*) FROM spock.sub_show_status() WHERE status = 'replicating';")" == 2 ]]; }
for s in $SITES; do wait_for 60 "site $s's two subscriptions replicating" replicating "$s"; done

q a "$DB" "INSERT INTO nets VALUES (1, 'the one network');
           INSERT INTO parent (site, v) SELECT 'a-seed', g::text FROM generate_series(1, 50) g;
           INSERT INTO child (parent_id, v) SELECT id, 'seed' FROM parent;"
for s in b c; do wait_for 60 "the seed rows on $s" count_is "$s" child 50; done
q b "$DB" "INSERT INTO sess (parent_id) SELECT id FROM parent ORDER BY id LIMIT 5;"
ev "seeded: 1 net, 50 parents and 50 children on every site; 5 sess rows on B, not replicated"

# B leaves the network, and restarts while it is off. Without the restart, a
# change already sent on a connection that outlives the cut is delivered when
# the network returns (TCP retransmits it for about 15 minutes), before the
# sender learns its slot is lost: a lab cut of seconds would carry some writes
# across. The restart drops those connections, as a cut of more than
# TCP's retransmission timeout does.
docker network disconnect "$NET" "$PFX-b"
docker restart "$PFX-b" >/dev/null
wait_ready "$PFX-b"
ev "B cut off and restarted at $(now)"
q b "$DB" "INSERT INTO parent (site, v) SELECT 'b-island', g::text FROM generate_series(1, 10) g;
           INSERT INTO child (parent_id, v) SELECT id, 'b-island' FROM parent WHERE site = 'b-island';"
CHANGED="$(q b "$DB" "SELECT id FROM parent WHERE site = 'a-seed' ORDER BY id LIMIT 1;")"
CHANGED_V="$(q a "$DB" "SELECT v FROM parent WHERE id = '$CHANGED';")"
q b "$DB" "UPDATE parent SET v = 'changed at b' WHERE id = '$CHANGED';"
DELETED="$(q a "$DB" "SELECT id FROM parent WHERE site = 'a-seed' ORDER BY id DESC LIMIT 1;")"
q a "$DB" "DELETE FROM parent WHERE id = '$DELETED';"
q a "$DB" "INSERT INTO parent (site, v) SELECT 'a-missed', g::text FROM generate_series(1, 20) g;"
q c "$DB" "INSERT INTO parent (site, v) SELECT 'c-during', g::text FROM generate_series(1, 5) g;"
ev "while B was away: B wrote 10 parents and 10 children and changed parent $CHANGED; A deleted parent $DELETED and wrote 20 parents; C wrote 5"

lost() { [[ "$(q "$1" postgres "SELECT coalesce(wal_status, '') FROM pg_replication_slots WHERE slot_name = '$2';")" == lost ]]; }
T0="$(date +%s)"
rounds=0
until lost a spk_netbird_site_a_sub_a_to_b && lost b spk_netbird_site_b_sub_b_to_a && lost b spk_netbird_site_b_sub_b_to_c; do
  rounds=$((rounds + 1))
  [[ "$rounds" -le 60 ]] || { ev "FAIL: the slots were not lost after 60 rounds of WAL"; exit 1; }
  for s in a b; do
    q "$s" "$DB" "INSERT INTO load (pad) SELECT (SELECT string_agg(md5(random()::text || g::text || i::text), '') FROM generate_series(1, 256) i)
                  FROM generate_series(1, 2000) g;"
    q "$s" postgres "CHECKPOINT;"
  done
done
ev "slots lost after $rounds rounds ($(( $(date +%s) - T0 ))s): A's for B, B's for A and for C"
for s in $SITES; do
  ev "  slots on $s: $(q "$s" postgres "SELECT string_agg(slot_name || '=' || coalesce(wal_status, ''), ' ' ORDER BY slot_name) FROM pg_replication_slots;")"
done

docker network connect "$NET" "$PFX-b"
ev "B back at $(now)"
sleep 10

# Grants the replication role holds before the rebuild, which the copy role
# also holds: each must still be held after it. A copy role a stopped run of
# B's left behind: the detector and the lost step must name it, and the
# reseed step must drop it and say so.
q b "$DB" "GRANT EXECUTE ON FUNCTION pg_catalog.pg_replication_origin_session_reset() TO replicator;"
q a "$DB" "GRANT SELECT ON TABLE child TO replicator;"
B_NODE="$(q b "$DB" "SELECT n.node_name FROM spock.local_node l JOIN spock.node n ON n.node_id = l.node_id;")"
STALE="spock_reseed_copy_$(printf %s "$B_NODE" | sha256sum | cut -c1-12)_999999"
q b postgres "CREATE ROLE $STALE NOLOGIN; GRANT $STALE TO replicator;"

# The detector, for B, with A and C.
rc=0
python3 "$HELPER" slots --node-psql "$(psql_of b)" --site-psql "$(psql_of a)" --peer-psql "c=$(psql_of c)" \
  > "$OUT/b-slots-before.txt" 2>&1 || rc=$?
sed 's/^/  b slots: /' "$OUT/b-slots-before.txt" >> "$EV"
ev "detector on B: exit $rc, $(grep -c 'cannot recover:' "$OUT/b-slots-before.txt" || true) lines that cannot recover"
ok=1
if [[ "$rc" != 1 ]] || ! grep -q '^GB-387: 3 Spock slot' "$OUT/b-slots-before.txt"; then ev "FAIL: the detector did not name the three lost slots"; ok=0; fi

# B's rebuild. The export step refuses until its digest is accepted.
R0="$(date +%s)"
step b lost --peer-psql "c=$(psql_of c)" || { ev "FAIL: B's lost step"; exit 1; }
step b caught-up || { ev "FAIL: B's caught-up step"; exit 1; }
rc=0; step b export || rc=$?
if [[ "$rc" != 1 ]] || ! grep -q '^GB-388: ' "$OUT/b-export.txt"; then ev "FAIL: B's export did not refuse with GB-388 (exit $rc)"; exit 1; fi
EXPORT="$OUT/b-journal.export.json"
DIGEST="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["digest"])' "$EXPORT")"
read -r N_REPLAY N_REVIEW <<<"$(python3 - "$EXPORT" <<'EOF'
import json, sys
d = json.load(open(sys.argv[1]))["databases"]["netbird"]["site_only"]
print(sum(len(t["replay"]) for t in d.values()), sum(len(t["review"]) for t in d.values()))
EOF
)"
ev "B's export: $N_REPLAY rows to replay, $N_REVIEW for review, digest $DIGEST"
[[ "$N_REPLAY" == 20 && "$N_REVIEW" == 3 ]] || { ev "FAIL: B's export holds $N_REPLAY to replay and $N_REVIEW for review, not 20 and 3 (the changed parent, the deleted parent and its child)"; ok=0; }
EMPTIED="$(python3 -c 'import json,sys; print(json.dumps(json.load(open(sys.argv[1]))["databases"]["netbird"]["plan"], sort_keys=True))' "$EXPORT")"
ev "B's copy plan: $EMPTIED"
[[ "$EMPTIED" == '{"copy": ["child", "parent"], "emptied": {"sess": 5}, "same": ["nets"]}' ]] || { ev "FAIL: B's plan is not: copy child and parent, empty sess (5 rows), leave nets"; ok=0; }
for st in export size; do
  step b "$st" --accept "$DIGEST" --peer-psql "c=$(psql_of c)" || { ev "FAIL: B's $st step"; exit 1; }
done
# A trigger that fires during the copy even in replica mode (ENABLE ALWAYS),
# as the revocation and hub-authority guards do, runs as the copy's role: the
# reseed step must refuse before the truncate (GB-485), emptying nothing.
q b "$DB" "CREATE FUNCTION guard_probe() RETURNS trigger LANGUAGE plpgsql AS \$\$ BEGIN PERFORM 1 FROM sess LIMIT 1; RETURN NEW; END \$\$;
           CREATE TRIGGER guard_probe BEFORE INSERT ON parent FOR EACH ROW EXECUTE FUNCTION guard_probe();
           ALTER TABLE parent ENABLE ALWAYS TRIGGER guard_probe;"
# B's own parents: a truncate empties them; C's writes still reach B through
# its subscription from C, so the table's total may grow meanwhile.
B_PARENTS="$(q b "$DB" "SELECT count(*) FROM parent WHERE site = 'b-island';")"
rc=0; step b reseed --accept "$DIGEST" --peer-psql "c=$(psql_of c)" || rc=$?
cp "$OUT/b-reseed.txt" "$OUT/b-reseed-refused.txt"
if [[ "$rc" != 1 ]] || ! grep -q '^GB-485: .*guard_probe' "$OUT/b-reseed-refused.txt"; then ev "FAIL: B's reseed did not refuse with GB-485 for parent's ALWAYS trigger (exit $rc)"; exit 1; fi
[[ "$(q b "$DB" "SELECT count(*) FROM sess;")" == 5 && "$(q b "$DB" "SELECT count(*) FROM parent WHERE site = 'b-island';")" == "$B_PARENTS" ]] \
  || { ev "FAIL: B's reseed emptied a table before refusing with GB-485"; ok=0; }
# The same trigger set to fire only in replica mode (ENABLE REPLICA), the mode
# the copy runs in: refused the same way.
q b "$DB" "ALTER TABLE parent ENABLE REPLICA TRIGGER guard_probe;"
rc=0; step b reseed --accept "$DIGEST" --peer-psql "c=$(psql_of c)" || rc=$?
cp "$OUT/b-reseed.txt" "$OUT/b-reseed-refused-replica.txt"
if [[ "$rc" != 1 ]] || ! grep -q '^GB-485: .*guard_probe.*ENABLE REPLICA' "$OUT/b-reseed-refused-replica.txt"; then
  ev "FAIL: B's reseed did not refuse with GB-485 for parent's ENABLE REPLICA trigger (exit $rc)"; exit 1
fi
[[ "$(q b "$DB" "SELECT count(*) FROM sess;")" == 5 && "$(q b "$DB" "SELECT count(*) FROM parent WHERE site = 'b-island';")" == "$B_PARENTS" ]] \
  || { ev "FAIL: B's reseed emptied a table before refusing with GB-485 (ENABLE REPLICA)"; ok=0; }
q b "$DB" "DROP TRIGGER guard_probe ON parent; DROP FUNCTION guard_probe();"
# Row-level security on a copied table, at the node and then at the founder:
# the copy's role owns neither table and may not bypass it, so the copy would
# write nothing (node) or read only what the policies show (founder). Refused
# before the truncate.
for side in b a; do
  q "$side" "$DB" "ALTER TABLE child ENABLE ROW LEVEL SECURITY;"
  rc=0; step b reseed --accept "$DIGEST" --peer-psql "c=$(psql_of c)" || rc=$?
  cp "$OUT/b-reseed.txt" "$OUT/b-reseed-refused-rls-$side.txt"
  q "$side" "$DB" "ALTER TABLE child DISABLE ROW LEVEL SECURITY;"
  if [[ "$rc" != 1 ]] || ! grep -q '^GB-485: .*child.*row-level security' "$OUT/b-reseed-refused-rls-$side.txt"; then
    ev "FAIL: B's reseed did not refuse with GB-485 for row-level security on child at site $side (exit $rc)"; exit 1
  fi
  [[ "$(q b "$DB" "SELECT count(*) FROM sess;")" == 5 && "$(q b "$DB" "SELECT count(*) FROM parent WHERE site = 'b-island';")" == "$B_PARENTS" ]] \
    || { ev "FAIL: B's reseed emptied a table before refusing with GB-485 (row-level security at $side)"; ok=0; }
done
# A node-psql command for <site> whose second spock.sub_resync_table fails,
# as a lost connection would make it: the reseed step stops after its
# truncate with one table marked for the copy and the subscription from the
# founder still disabled.
failer() { # failer <site> <file>
  cat > "$2" <<EOF
#!/usr/bin/env bash
in="\$(cat)"
case "\$in" in *sub_resync_table*)
  if [ -e "$2.marked" ]; then echo 'ERROR:  the connection to the server was lost' >&2; exit 2; fi
  : > "$2.marked" ;;
esac
printf '%s\n' "\$in" | docker exec -i $PFX-$1 psql -U postgres "\$@"
EOF
  chmod 700 "$2"
}
# B's reseed step stops so. While it is stopped, A writes to nets, which was
# the same on A and B and so was not truncated, and then A's new slot for B's
# subscription from A is lost too (the subscription is disabled, so nothing
# reads it). Run again, the step drops and creates that subscription again,
# so the change to nets is in no slot: the step must copy nets as well as
# the tables its first run truncated, all of them again.
failer b "$OUT/node-psql-b-fails-at-second-mark"
rc=0
python3 "$HELPER" reseed --node-psql "$OUT/node-psql-b-fails-at-second-mark" --site-psql "$(psql_of a)" --peer-psql "c=$(psql_of c)" \
  --journal "$OUT/b-journal.json" --wait 300 --accept "$DIGEST" > "$OUT/b-reseed.txt" 2>&1 || rc=$?
sed "s/^/  b reseed (second mark fails): /" "$OUT/b-reseed.txt" >> "$EV"
ev "b step reseed, the second mark failing: exit $rc"
cp "$OUT/b-reseed.txt" "$OUT/b-reseed-first.txt"
if [[ "$rc" != 2 ]] || ! grep -q "^reseed: $DB: truncated here" "$OUT/b-reseed-first.txt"; then
  ev "FAIL: B's reseed step with the second mark failing did not stop after its truncate (exit $rc)"; exit 1
fi
[[ "$(q b "$DB" "SELECT sub_enabled FROM spock.subscription WHERE sub_name = 'sub_a_to_b';")" == f ]] \
  || { ev "FAIL: the subscription from the founder is not left disabled by the failing mark"; exit 1; }
q a "$DB" "INSERT INTO nets VALUES (2, 'written at A while B copies');"
rounds=0
until lost a spk_netbird_site_a_sub_a_to_b; do
  rounds=$((rounds + 1))
  [[ "$rounds" -le 60 ]] || { ev "FAIL: A's new slot for B was not lost after 60 rounds of WAL"; exit 1; }
  q a "$DB" "INSERT INTO load (pad) SELECT (SELECT string_agg(md5(random()::text || g::text || i::text), '') FROM generate_series(1, 256) i)
             FROM generate_series(1, 2000) g;"
  q a postgres "CHECKPOINT;"
done
ev "A's new slot for B lost after $rounds rounds, while B's reseed was stopped"
# The run that creates that subscription again stops before it copies: B
# holds a table it does not replicate, with a row that references nets, which
# the accepted export does not name, so the truncate that now covers nets
# would empty it. The run after it, with that table accepted, must still know
# the subscription was created again and copy nets.
q b "$DB" "CREATE TABLE nets_note (id int PRIMARY KEY, nid int NOT NULL REFERENCES nets(id)); INSERT INTO nets_note VALUES (1, 1);"
rc=0; step b reseed --accept "$DIGEST" --peer-psql "c=$(psql_of c)" || rc=$?
cp "$OUT/b-reseed.txt" "$OUT/b-reseed-recreated-refused.txt"
if [[ "$rc" != 1 ]] || ! grep -q "^reseed: $DB the node's sub_a_to_b: created again" "$OUT/b-reseed-recreated-refused.txt" \
   || ! grep -q "^GB-388: $DB: the truncate would now also empty nets_note (1 rows)" "$OUT/b-reseed-recreated-refused.txt"; then
  ev "FAIL: B's reseed step that created its subscription from A again did not stop on nets_note (exit $rc)"; exit 1
fi
NOTE_ACCEPT="$(sed -n 's/.*run this step again with --accept \([0-9a-f]\{64\}\).*/\1/p' "$OUT/b-reseed-recreated-refused.txt" | head -1)"
[[ -n "$NOTE_ACCEPT" ]] || { ev "FAIL: B's GB-388 on nets_note gives no --accept"; exit 1; }
rc=0; step b reseed --accept "$NOTE_ACCEPT" --peer-psql "c=$(psql_of c)" || rc=$?
cp "$OUT/b-reseed.txt" "$OUT/b-reseed-recreated.txt"
if [[ "$rc" != 0 ]] || ! grep -q "^reseed: $DB: truncated here in repair mode (not replicated): child, nets, parent" "$OUT/b-reseed-recreated.txt"; then
  ev "FAIL: B's reseed step run again after its subscription from A was created again did not copy nets with the tables it truncated (exit $rc)"; exit 1
fi
# The reseed step run again after its truncate, as a run that stopped there
# would be: the node no longer holds its own rows, so the accepted export must
# stand (no GB-388), and while the copy is under way the step must stop before
# truncating again and send the run to the synced step. The export step run
# again must keep the export file the replay step reads.
EXPORT_SHA="$(sha256sum < "$EXPORT")"
rc=0; step b reseed --accept "$DIGEST" --peer-psql "c=$(psql_of c)" || rc=$?
grep -q "truncated by an earlier run of this step" "$OUT/b-reseed.txt" \
  || { ev "FAIL: B's reseed step run again did not say the tables were truncated already"; ok=0; }
if grep -q '^GB-388' "$OUT/b-reseed.txt"; then ev "FAIL: B's reseed step run again after its truncate refused with GB-388"; ok=0; fi
if [[ "$rc" != 0 ]] && ! grep -q "run the synced step, which waits for it; $DB was truncated by an earlier run of this step and its copy is under way" "$OUT/b-reseed.txt"; then
  ev "FAIL: B's reseed step run again after its truncate failed (exit $rc) other than by sending the run to the synced step"; exit 1
fi
step b export --accept "$DIGEST" --peer-psql "c=$(psql_of c)" || { ev "FAIL: B's export step run again after the truncate"; exit 1; }
[[ "$(sha256sum < "$EXPORT")" == "$EXPORT_SHA" ]] || { ev "FAIL: B's export file was written again after the truncate"; ok=0; }
for st in synced replay converged; do
  step b "$st" --accept "$DIGEST" --peer-psql "c=$(psql_of c)" || { ev "FAIL: B's $st step"; exit 1; }
done
ev "B rebuilt in $(( $(date +%s) - R0 ))s"
# Once B's synced step has passed, no copy role is left at the node or the
# founder, whichever run of the reseed step made it.
for s in a b; do
  left="$(q "$s" postgres "SELECT string_agg(rolname, ',') FROM pg_roles WHERE rolname LIKE 'spock\_reseed\_copy\_%';")"
  [[ -z "$left" ]] || { ev "FAIL: a copy role is left on $s after B's synced step: $left"; ok=0; }
done
HANDBACK="$OUT/b-journal.handback.json"
grep -q "$CHANGED" "$HANDBACK" || { ev "FAIL: B's changed row is not in its hand-back file"; ok=0; }

# C's subscription from B is lost (B's slot for it): C is rebuilt from A, with B as a peer.
rc=0
python3 "$HELPER" slots --node-psql "$(psql_of c)" --site-psql "$(psql_of a)" --peer-psql "b=$(psql_of b)" \
  > "$OUT/c-slots-before.txt" 2>&1 || rc=$?
sed 's/^/  c slots: /' "$OUT/c-slots-before.txt" >> "$EV"
ev "detector on C: exit $rc"
# The replication role is a superuser at A for C's rebuild: no copy role is
# made there, only on C.
q a postgres "ALTER ROLE replicator SUPERUSER;"
R0="$(date +%s)"
for st in lost caught-up export size; do
  step c "$st" --peer-psql "b=$(psql_of b)" || { ev "FAIL: C's $st step"; exit 1; }
done
# C's reseed step stops after its truncate with parent marked and child not.
# While it is stopped, A writes to nets, which was the same on A and C and so
# was not truncated; C's subscription from A keeps its slot. Run again, the
# step resumes the copy: it marks child only, does not truncate again, and
# does not copy nets, whose change from A arrives through the subscription.
failer c "$OUT/node-psql-c-fails-at-second-mark"
rc=0
python3 "$HELPER" reseed --node-psql "$OUT/node-psql-c-fails-at-second-mark" --site-psql "$(psql_of a)" --peer-psql "b=$(psql_of b)" \
  --journal "$OUT/c-journal.json" --wait 300 > "$OUT/c-reseed.txt" 2>&1 || rc=$?
sed "s/^/  c reseed (second mark fails): /" "$OUT/c-reseed.txt" >> "$EV"
ev "c step reseed, the second mark failing: exit $rc"
cp "$OUT/c-reseed.txt" "$OUT/c-reseed-first.txt"
if [[ "$rc" != 2 ]] || ! grep -q "^reseed: $DB: truncated here" "$OUT/c-reseed-first.txt"; then
  ev "FAIL: C's reseed step with the second mark failing did not stop after its truncate (exit $rc)"; exit 1
fi
q a "$DB" "INSERT INTO nets VALUES (3, 'written at A while C copies');"
rc=0; step c reseed --peer-psql "b=$(psql_of b)" || rc=$?
cp "$OUT/c-reseed.txt" "$OUT/c-reseed-resumed.txt"
if [[ "$rc" != 0 ]] || ! grep -q "^reseed: $DB: the copy an earlier run of this step started is resumed: parent already marked for it; marked now: child$" "$OUT/c-reseed-resumed.txt"; then
  ev "FAIL: C's reseed step run again with the subscription disabled after the truncate did not resume the copy (exit $rc)"; exit 1
fi
! grep -q "^reseed: $DB: truncated here" "$OUT/c-reseed-resumed.txt" \
  || { ev "FAIL: C's reseed step resumed the copy by truncating again"; ok=0; }
for st in synced replay converged; do
  step c "$st" --peer-psql "b=$(psql_of b)" || { ev "FAIL: C's $st step"; exit 1; }
done
ev "C rebuilt in $(( $(date +%s) - R0 ))s"
q a postgres "ALTER ROLE replicator NOSUPERUSER;"

[[ "$(q b "$DB" "SELECT count(*) FROM sess;")" == 0 ]] || { ev "FAIL: B's sess was not emptied by the truncate"; ok=0; }
# The copy ran as the replication role through a copy role on each side, and
# each copy role was dropped by the synced step: none is left on any site, the
# role holds nothing it did not hold before, and what it held before it holds.
for s in $SITES; do
  left="$(q "$s" postgres "SELECT string_agg(rolname, ',') FROM pg_roles WHERE rolname LIKE 'spock\_reseed\_copy\_%';")"
  [[ -z "$left" ]] || { ev "FAIL: a copy role is left on $s: $left"; ok=0; }
  held="$(q "$s" "$DB" "SELECT has_function_privilege('replicator', 'pg_catalog.pg_replication_origin_session_setup(text)', 'EXECUTE')
                       OR has_parameter_privilege('replicator', 'session_replication_role', 'SET')
                       OR has_table_privilege('replicator', 'parent', 'SELECT')
                       OR has_table_privilege('replicator', 'parent', 'INSERT')
                       OR has_table_privilege('replicator', 'child', 'INSERT')
                       OR has_table_privilege('replicator', 'spock.progress', 'INSERT,UPDATE');")"
  [[ "$held" == f ]] || { ev "FAIL: the replication role on $s holds a privilege the copy role held"; ok=0; }
done
[[ "$(q b "$DB" "SELECT has_function_privilege('replicator', 'pg_catalog.pg_replication_origin_session_reset()', 'EXECUTE');")" == t ]] \
  || { ev "FAIL: B's replication role lost the EXECUTE it held before the rebuild"; ok=0; }
[[ "$(q a "$DB" "SELECT has_table_privilege('replicator', 'child', 'SELECT');")" == t ]] \
  || { ev "FAIL: A's replication role lost the SELECT on child it held before the rebuild"; ok=0; }
grep -q "^slots: at the node: a copy role a reseed left: $STALE" "$OUT/b-slots-before.txt" \
  || { ev "FAIL: the detector on B did not name the copy role a stopped run left"; ok=0; }
grep -q "^lost: at the node: a copy role a reseed left: $STALE" "$OUT/b-lost.txt" \
  || { ev "FAIL: B's lost step did not name the copy role a stopped run left"; ok=0; }
grep -q "at the node: the copy role $STALE an earlier run left was there: dropped" "$OUT/b-reseed-first.txt" \
  || { ev "FAIL: B's reseed step did not drop and name the copy role a stopped run left"; ok=0; }
for side in node founder; do
  grep -q "for the copy, at the $side: role spock_reseed_copy_.* made, replicator a member of it" "$OUT/b-reseed-first.txt" \
    || { ev "FAIL: B's reseed step made no copy role at the $side"; ok=0; }
done
grep -q "the copy is over, at the node: role spock_reseed_copy_.* dropped" "$OUT/c-synced.txt" \
  || { ev "FAIL: C's synced step did not drop the copy role on C"; ok=0; }
grep -q "for the copy, at the node: role spock_reseed_copy_" "$OUT/c-reseed-first.txt" \
  || { ev "FAIL: C's reseed step made no copy role on C"; ok=0; }
! grep -q "for the copy, at the founder" "$OUT/c-reseed-first.txt" "$OUT/c-reseed-resumed.txt" \
  || { ev "FAIL: C's reseed step made a copy role at A, where the replication role is a superuser"; ok=0; }

# Every site writes once more; each write reaches the other two.
for s in $SITES; do q "$s" "$DB" "INSERT INTO parent (site, v) VALUES ('$s-after', 'after the rebuild');"; done
for t in nets parent child; do
  wait_for 60 "$t the same on the three sites" same_everywhere "$t" || ok=0
  ev "$t: A $(sum_of a "$t") | B $(sum_of b "$t") | C $(sum_of c "$t")"
done
for s in $SITES; do
  n="$(q "$s" "$DB" "SELECT count(*) FROM parent WHERE site = 'b-island';") $(q "$s" "$DB" "SELECT count(*) FROM child WHERE v = 'b-island';")"
  [[ "$n" == "10 10" ]] || { ev "FAIL: site $s holds $n of B's 10 parents and 10 children"; ok=0; }
  [[ "$(q "$s" "$DB" "SELECT count(*) FROM parent WHERE id = '$DELETED';")" == 0 ]] || { ev "FAIL: A's deleted parent is back on $s"; ok=0; }
  [[ "$(q "$s" "$DB" "SELECT v FROM parent WHERE id = '$CHANGED';")" == "$CHANGED_V" ]] || { ev "FAIL: the changed parent on $s does not read A's version"; ok=0; }
  [[ "$(q "$s" "$DB" "SELECT count(*) FROM parent WHERE site LIKE '%-after';")" == 3 ]] || { ev "FAIL: site $s does not hold the three writes made after the rebuild"; ok=0; }
  [[ "$(q "$s" "$DB" "SELECT count(*) FROM nets;")" == 3 ]] || { ev "FAIL: site $s does not hold the three nets (A wrote two while B's and C's copies were stopped)"; ok=0; }
done
for s in b c; do
  other=c; [[ "$s" == c ]] && other=b
  rc=0
  python3 "$HELPER" slots --node-psql "$(psql_of "$s")" --site-psql "$(psql_of a)" --peer-psql "$other=$(psql_of "$other")" \
    > "$OUT/$s-slots-after.txt" 2>&1 || rc=$?
  sed "s/^/  $s slots: /" "$OUT/$s-slots-after.txt" >> "$EV"
  [[ "$rc" == 0 ]] || { ev "FAIL: the detector finds a lost slot on $s after the rebuild (exit $rc)"; ok=0; }
done
ev "finished $(now)"
[[ "$ok" == 1 ]] && ev "PASS" && exit 0
ev "FAIL"
exit 1
