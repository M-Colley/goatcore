#!/usr/bin/env bash
# shellcheck disable=SC2329  # cleanup runs from the EXIT trap; the predicates run through wait_for
# The rebuild of a site whose Spock slots were invalidated, for databases that
# carry the platform-admin guard (ops/postgres/spock/hub-authority/kratos.sql,
# ADR 1205 D10), on two postgres-spock containers
# (docs/operations/spock-site-rebuild.md).
#
# A and B replicate identities both ways in two databases, as
# spock-mesh-peering wires them, and every site installs the guard in both.
# goat.hub_site is site_a on both sites. In kratos the Spock nodes are site_a
# and site_b, so A, the founder, is the hub. In other the nodes are other_a and
# other_b, so the founder is not the hub there. The replication role is a
# superuser on both sites: a copied table carrying the guard's ENABLE ALWAYS
# trigger is copied only by one (GB-485).
#
# A grants PLATFORM-ADMIN to two identities in kratos; B takes them. B is cut
# off and restarted, and while it is away A grants a third in kratos, and in
# other holds a fourth (written with the guard set aside, as no node there is
# the hub). WAL is written until A's slots for B and B's for A read
# wal_status = lost (CAP, 64MB by default). B returns and is rebuilt from A
# with spock-reseed.py's eight steps, as `goatbuilder join-node --reseed` runs
# them. Before its lost step, B holds a copy marker an earlier run left, and
# a role that is not a superuser tries to write one. Between its reseed and
# synced steps, a session at B that looks like the copy grants PLATFORM-ADMIN
# to an identity the hub does not hold.
#
# Exit 0 when:
#   - B's kratos holds PLATFORM-ADMIN for exactly the identities A's does (the
#     three from the hub, copied), and B's guard logged none of them;
#   - in other, the copy from a founder that is not the hub carried no
#     PLATFORM-ADMIN: B holds the fourth identity without it, logged by the
#     guard, and the reseed step names other's founder as not the hub;
#   - a marker written by a role that is not a superuser is refused, the
#     lost step deletes and names the marker an earlier run left, and no
#     marker is left on B after the synced step;
#   - the synced step refuses with GB-349 naming the identity granted at B in
#     the copy's window, and passes once that identity is removed at B;
#   - the replay and converged steps pass, A's revocation of the fourth
#     identity's PLATFORM-ADMIN in other having reached B.
# 1 otherwise.
#
#   IMAGE      postgres-spock image built from ops/postgres/spock (required)
#   HELPER     ops/scripts/spock-reseed.py (default: the one in this checkout)
#   GUARD_SQL  the guard (default: the one in this checkout)
#   CAP        max_slot_wal_keep_size on both sites (default 64MB)
#   OUT        a folder for the record (default: a new temporary folder)
#   HARNESS_PFX / HARNESS_NET  container prefix and network name
#   KEEP=1     leave the containers up
#
# A run writes a few hundred megabytes of WAL and takes a few minutes. It is
# not in CI. Linux Docker only, as every multi-site test in this directory.

set -euo pipefail
cd "$(dirname "$0")"

IMAGE="${IMAGE:?set IMAGE to a postgres-spock image}"
HELPER="${HELPER:-$(cd ../../../../scripts && pwd)/spock-reseed.py}"
GUARD="${GUARD_SQL:-$(cd ../../hub-authority && pwd)/kratos.sql}"
CAP="${CAP:-64MB}"
PFX="${HARNESS_PFX:-krb}"
NET="${HARNESS_NET:-kratos-reseed-net}"
PW="partition"
DBS="kratos other"
OUT="${OUT:-$(mktemp -d)}"
mkdir -p "$OUT/logs"
EV="$OUT/events.txt"
: > "$EV"
ev() { echo "$*" | tee -a "$EV"; }
now() { date -u +%Y-%m-%dT%H:%M:%SZ; }
SITES="a b"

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
  if [[ "${KEEP:-0}" == 1 ]]; then echo "KEEP=1, leaving $PFX-a $PFX-b up"; return; fi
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

wait_for() { # wait_for <seconds> <description> <command...>
  local secs="$1" what="$2"
  shift 2
  for _ in $(seq 1 "$secs"); do
    "$@" >/dev/null 2>&1 && return 0
    sleep 1
  done
  ev "FAIL: $what, after ${secs}s"
  return 1
}

admins() { # admins <site> <db>: the ids holding PLATFORM-ADMIN, one line
  q "$1" "$2" "SELECT coalesce(string_agg(id::text, ',' ORDER BY id), '') FROM identities
               WHERE coalesce(metadata_public -> 'groups', '[]') ? 'PLATFORM-ADMIN';"
}
count_is() { [[ "$(q "$1" "$2" "SELECT count(*) FROM identities;")" == "$3" ]]; }

step() { # step <step> [extra args...]: one helper step for B, from A
  local st="$1" rc=0
  shift
  python3 "$HELPER" "$st" --node-psql "$(psql_of b)" --site-psql "$(psql_of a)" \
    --journal "$OUT/b-journal.json" "$@" > "$OUT/b-$st.txt" 2>&1 || rc=$?
  sed "s/^/  b $st: /" "$OUT/b-$st.txt" >> "$EV"
  ev "b step $st: exit $rc"
  return "$rc"
}

ev "image $IMAGE ($(docker image inspect "$IMAGE" --format '{{.Id}}'))"
ev "helper $HELPER (sha256 $(sha256sum "$HELPER" | cut -d' ' -f1))"
ev "guard $GUARD (sha256 $(sha256sum "$GUARD" | cut -d' ' -f1))"
ev "started $(now)"
docker network create "$NET" >/dev/null
for s in $SITES; do
  docker run -d --name "$PFX-$s" --network "$NET" -e POSTGRES_PASSWORD="$PW" "$IMAGE" \
    postgres -c config_file=/etc/postgresql/postgresql.conf -c cluster_name="site_$s" \
    -c max_slot_wal_keep_size="$CAP" -c max_wal_size="$CAP" -c min_wal_size=32MB >/dev/null
done
for s in $SITES; do wait_ready "$PFX-$s"; done

node_of() { # node_of <site> <db>
  if [[ "$2" == kratos ]]; then echo "site_$1"; else echo "other_$1"; fi
}
for s in $SITES; do
  q "$s" postgres "CREATE ROLE replicator WITH SUPERUSER REPLICATION LOGIN PASSWORD '$PW';"
  # The SET makes goat.hub_site a known name in the session, which ALTER
  # SYSTEM needs (as the ory-narrow-repset role writes it).
  docker exec "$PFX-$s" psql -U postgres -v ON_ERROR_STOP=1 -q \
    -c "SET goat.hub_site = '';" -c "ALTER SYSTEM SET goat.hub_site = 'site_a';"
  q "$s" postgres "SELECT pg_reload_conf();" >/dev/null
  docker exec --user root "$PFX-$s" bash -c \
    "echo 'host all replicator 0.0.0.0/0 scram-sha-256' >> /etc/postgresql/pg_hba.conf"
  q "$s" postgres "SELECT pg_reload_conf();" >/dev/null
  [[ "$(q "$s" postgres "SELECT 1 FROM pg_database WHERE datname = 'other';")" == 1 ]] || q "$s" postgres "CREATE DATABASE other;"
  for d in $DBS; do
    q "$s" "$d" "CREATE EXTENSION IF NOT EXISTS spock;"
    q "$s" "$d" "CREATE TABLE identities (id uuid PRIMARY KEY DEFAULT gen_random_uuid(), metadata_public jsonb);
                 CREATE TABLE load (id bigserial PRIMARY KEY, pad text NOT NULL);"
    docker exec -i "$PFX-$s" psql -U postgres -d "$d" -v ON_ERROR_STOP=1 -q \
      -c "SET client_min_messages = warning;" -f - < "$GUARD"
    q "$s" "$d" "SELECT spock.node_create('$(node_of "$s" "$d")', 'host=$PFX-$s dbname=$d user=replicator password=$PW');" >/dev/null
    q "$s" "$d" "SELECT spock.repset_add_table('default', 'identities');" >/dev/null
  done
done
for d in $DBS; do
  for sub in $SITES; do
    for prov in $SITES; do
      [[ "$sub" == "$prov" ]] && continue
      q "$sub" "$d" "SELECT spock.sub_create(
          subscription_name := 'sub_${prov}_to_${sub}',
          provider_dsn      := 'host=$PFX-$prov dbname=$d user=replicator password=$PW',
          replication_sets  := ARRAY['default'],
          synchronize_data  := false,
          forward_origins   := ARRAY[]::text[]);" >/dev/null
    done
  done
done
replicating() { [[ "$(q "$1" "$2" "SELECT count(*) FROM spock.sub_show_status() WHERE status = 'replicating';")" == 1 ]]; }
for s in $SITES; do for d in $DBS; do wait_for 60 "$s's subscription in $d replicating" replicating "$s" "$d"; done; done

admin='{"groups":["PLATFORM-ADMIN","OPS"]}'
plain='{"groups":["OPS"]}'
q a kratos "INSERT INTO identities (metadata_public) SELECT '$admin' FROM generate_series(1, 2);
            INSERT INTO identities (metadata_public) SELECT '$plain' FROM generate_series(1, 3);"
q a other "INSERT INTO identities (metadata_public) SELECT '$plain' FROM generate_series(1, 3);"
wait_for 60 "the seed rows on B" count_is b kratos 5
wait_for 60 "the seed rows on B in other" count_is b other 3
[[ "$(admins b kratos)" == "$(admins a kratos)" ]] || { ev "FAIL: B did not keep the hub's two grants as applied"; exit 1; }
ev "seeded: kratos 2 platform admins and 3 others from the hub, on A and B; other 3 identities"

docker network disconnect "$NET" "$PFX-b"
docker restart "$PFX-b" >/dev/null
wait_ready "$PFX-b"
ev "B cut off and restarted at $(now)"
q a kratos "INSERT INTO identities (metadata_public) VALUES ('$admin'), ('$plain'), ('$plain');"
q a other "ALTER TABLE identities DISABLE TRIGGER goat_platform_admin_ceiling;
           INSERT INTO identities (metadata_public) VALUES ('$admin');
           ALTER TABLE identities ENABLE ALWAYS TRIGGER goat_platform_admin_ceiling;"
OTHER_ADMIN="$(admins a other)"
ev "while B was away: A granted a third platform admin in kratos; other at A holds one ($OTHER_ADMIN)"

lost_n() { q "$1" postgres "SELECT count(*) FROM pg_replication_slots WHERE wal_status = 'lost';"; }
T0="$(date +%s)"
rounds=0
until [[ "$(lost_n a)" == 2 && "$(lost_n b)" == 2 ]]; do
  rounds=$((rounds + 1))
  [[ "$rounds" -le 60 ]] || { ev "FAIL: the slots were not lost after 60 rounds of WAL"; exit 1; }
  for s in $SITES; do
    q "$s" kratos "INSERT INTO load (pad) SELECT (SELECT string_agg(md5(random()::text || g::text || i::text), '') FROM generate_series(1, 256) i)
                   FROM generate_series(1, 2000) g;"
    q "$s" postgres "CHECKPOINT;"
  done
done
ev "slots lost after $rounds rounds ($(( $(date +%s) - T0 ))s)"
for s in $SITES; do
  ev "  slots on $s: $(q "$s" postgres "SELECT string_agg(slot_name || '=' || coalesce(wal_status, ''), ' ' ORDER BY slot_name) FROM pg_replication_slots;")"
done
docker network connect "$NET" "$PFX-b"
ev "B back at $(now)"
sleep 10

ok=1
# A marker only a superuser writes: a role that is not one is refused.
q b kratos "CREATE ROLE kratos_app NOLOGIN; GRANT SELECT, INSERT, UPDATE ON identities TO kratos_app;"
if [[ "$(q b kratos "SELECT to_regclass('public.goat_reseed_copy') IS NOT NULL;")" != t ]]; then
  ev "FAIL: the guard at B has no goat_reseed_copy"; ok=0
elif q b kratos "SET ROLE kratos_app; INSERT INTO goat_reseed_copy (sub_name, copy_user) VALUES ('sub_a_to_b', 'kratos_app');" >/dev/null 2>&1; then
  ev "FAIL: a role that is not a superuser wrote a copy marker"; ok=0
else
  ev "a copy marker written by a role that is not a superuser: refused"
fi
# A marker an earlier run left: the lost step deletes it and names it, before
# anything else is done.
q b kratos "INSERT INTO goat_reseed_copy (sub_name, copy_user) VALUES ('sub_gone', 'replicator');" >/dev/null 2>&1 \
  || ev "FAIL: no copy marker could be left at B"

step lost || { ev "FAIL: B's lost step"; exit 1; }
grep -q "^lost: kratos: a copy marker an earlier run left: sub_gone (role replicator, .*): deleted$" "$OUT/b-lost.txt" \
  || { ev "FAIL: B's lost step did not name and delete the marker an earlier run left"; ok=0; }
[[ "$(q b kratos "SELECT count(*) FROM goat_reseed_copy;")" == 0 ]] \
  || { ev "FAIL: a copy marker an earlier run left is still at B after the lost step"; ok=0; }
step caught-up || { ev "FAIL: B's caught-up step"; exit 1; }
rc=0; step export || rc=$?
ACCEPT=()
if [[ "$rc" == 1 ]] && grep -q '^GB-388: ' "$OUT/b-export.txt"; then
  ACCEPT=(--accept "$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["digest"])' "$OUT/b-journal.export.json")")
elif [[ "$rc" != 0 ]]; then
  ev "FAIL: B's export step (exit $rc)"; exit 1
fi
# The founder's role for the copy is not a superuser, so the reseed step
# makes a copy role at A too (at B the role stays a superuser, as the guard's
# tables need).
# It holds what the mesh's replication role does (spock-mesh-peering):
# the spock schema, and no table.
for d in $DBS; do
  q a "$d" "GRANT USAGE ON SCHEMA spock TO replicator; GRANT SELECT ON ALL TABLES IN SCHEMA spock TO replicator;
            GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA spock TO replicator;"
done
q a postgres "ALTER ROLE replicator NOSUPERUSER;"
for st in export size reseed; do
  step "$st" "${ACCEPT[@]}" || { ev "FAIL: B's $st step"; exit 1; }
done
grep -q "^reseed: kratos: for the copy, at the founder: role spock_reseed_copy_" "$OUT/b-reseed.txt" \
  || { ev "FAIL: B's reseed step made no copy role at the founder, so the roles left at GB-349 are not checked"; ok=0; }
grep -q "^reseed: kratos: the founder site_a is the hub" "$OUT/b-reseed.txt" \
  || { ev "FAIL: B's reseed step did not name kratos's founder as the hub"; ok=0; }
grep -q "^reseed: other: the founder other_a is not the hub" "$OUT/b-reseed.txt" \
  || { ev "FAIL: B's reseed step did not name other's founder as not the hub"; ok=0; }
[[ "$(q b other "SELECT count(*) FROM goat_reseed_copy;" 2>/dev/null)" == 0 ]] || { ev "FAIL: a copy marker was written in other, or other has none"; ok=0; }

# In the copy's window, a session at B that is the copy in every way the
# guard can see (the subscription's role, application_name <sub>_copy, an
# origin session) grants PLATFORM-ADMIN to an identity the hub does not hold.
# The guard keeps it, as it keeps the copy's rows; the synced step must catch
# it.
q b kratos "SELECT pg_replication_origin_create('harness_window');" >/dev/null
EXTRA="$(docker exec -e PGPASSWORD="$PW" "$PFX-b" psql -h 127.0.0.1 -U replicator -d kratos -v ON_ERROR_STOP=1 -tAXq \
  -c "SET application_name = 'sub_a_to_b_copy'; SELECT pg_replication_origin_session_setup('harness_window');
      INSERT INTO identities (metadata_public) VALUES ('$admin') RETURNING id;" | grep -E '^[0-9a-f-]{36}$')"
ev "granted in the copy's window at B, as the copy's role: $EXTRA"
[[ "$(q b kratos "SELECT metadata_public -> 'groups' ? 'PLATFORM-ADMIN' FROM identities WHERE id = '$EXTRA';")" == t ]] \
  || { ev "FAIL: the grant made as the copy in its window was not kept, so the synced step's check is not exercised"; ok=0; }
rc=0; step synced "${ACCEPT[@]}" --wait 60 || rc=$?
cp "$OUT/b-synced.txt" "$OUT/b-synced-refused.txt"
if [[ "$rc" != 1 ]] || ! grep -q "^GB-349: kratos: .*$EXTRA" "$OUT/b-synced-refused.txt"; then
  ev "FAIL: B's synced step did not refuse with GB-349 naming $EXTRA (exit $rc)"; ok=0
fi
# Every table is copied by the time GB-349 refuses: the copy's roles are gone
# already, on both sides, while the refusal waits for the operator.
for s in a b; do
  left_roles="$(q "$s" postgres "SELECT string_agg(rolname, ',') FROM pg_roles WHERE rolname LIKE 'spock\_reseed\_copy\_%';")"
  [[ -z "$left_roles" ]] || { ev "FAIL: GB-349 refused with the copy roles still there at $s: $left_roles"; ok=0; }
done
q b kratos "DELETE FROM identities WHERE id = '$EXTRA';"
step synced "${ACCEPT[@]}" --wait 300 || { ev "FAIL: B's synced step after the extra grant was removed"; exit 1; }
q a postgres "ALTER ROLE replicator SUPERUSER;"
for d in $DBS; do
  [[ "$(q b "$d" "SELECT count(*) FROM goat_reseed_copy;" 2>/dev/null)" == 0 ]] || { ev "FAIL: a copy marker is left on B in $d, or $d has none"; ok=0; }
done

# kratos: the hub's grants were copied and kept.
A_ADM="$(admins a kratos)"; B_ADM="$(admins b kratos)"
ev "kratos platform admins: A $A_ADM | B $B_ADM"
[[ -n "$A_ADM" && "$A_ADM" == "$B_ADM" && "$(tr ',' '\n' <<<"$A_ADM" | wc -l)" == 3 ]] \
  || { ev "FAIL: B's kratos does not hold PLATFORM-ADMIN for exactly the hub's three"; ok=0; }
logged="$(q b kratos "SELECT count(*) FROM goat_ceiling_refused WHERE identity_id::text = ANY(string_to_array('$A_ADM', ','));")"
[[ "$logged" == 0 ]] || { ev "FAIL: B's guard stripped $logged of the hub's grants"; ok=0; }
# other: the copy from a founder that is not the hub carried no PLATFORM-ADMIN.
[[ -z "$(admins b other)" ]] || { ev "FAIL: B's other holds PLATFORM-ADMIN copied from a founder that is not the hub"; ok=0; }
[[ "$(q b other "SELECT count(*) FROM goat_ceiling_refused WHERE identity_id = '$OTHER_ADMIN';")" -ge 1 ]] \
  || { ev "FAIL: B's guard did not log the grant it stripped from other's copy"; ok=0; }
q a other "UPDATE identities SET metadata_public = '$plain' WHERE id = '$OTHER_ADMIN';"
ev "A revoked PLATFORM-ADMIN from $OTHER_ADMIN in other"

for st in replay converged; do
  step "$st" "${ACCEPT[@]}" || { ev "FAIL: B's $st step"; ok=0; }
done
ev "finished $(now)"
[[ "$ok" == 1 ]] && ev "PASS" && exit 0
ev "FAIL"
exit 1
