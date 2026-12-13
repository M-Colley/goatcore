#!/usr/bin/env bash
# restore_site on real Spock (ADR 1205 D4): two postgres-spock containers, the
# hub site_a and the site site_b, each with the netbird ledger
# (hub-authority/netbird.sql) and a replicated table t; the hub's applier
# (spock-hub-directives.sh) carries out the directives.
#
#   1. sever_site site_b, then site_b writes; restore_site with no rebuild:
#      the hub's subscription from site_b replicates again, the write site_b
#      made while severed is not applied at the hub, and a write after the
#      restore is.
#   2. sever_site site_b again; site_b is rebuilt (a new container), seeded
#      from the hub and subscribes from it; restore_site: the hub's
#      subscription from site_b replicates again and site_b's next write
#      reaches the hub.
#
# In both, while site_b is severed and not restored, the rebuild
# (spock-reseed.py, join-node --reseed) refuses site_b at its first step
# (GB-682): it would re-create the hub's subscription from site_b with no
# restore_site and replay what site_b wrote while severed. After the
# restore_site it no longer refuses for that reason.
#
# Usage (Linux Docker, CI):  IMAGE=postgres-spock:harness ./restore.sh
#   HUB_DIRECTIVES_SCRIPT names another applier to run (default: the role's).

set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../../../../.." && pwd)"
IMAGE="${IMAGE:?set IMAGE to a postgres-spock image}"
PFX="hub-restore-$$"
NET="$PFX-net"
PW=hub-restore-not-secret
LEDGER="$REPO/ops/postgres/spock/hub-authority/netbird.sql"
APPLIER="${HUB_DIRECTIVES_SCRIPT:-$REPO/ops/ansible/roles/spock-hub-directives/files/spock-hub-directives.sh}"
# shellcheck source=../lib/two-site.sh
source "$HERE/../lib/two-site.sh"
WORK="$(mktemp -d)"
trap 'ts_down; rm -rf "$WORK"' EXIT

fails=0
ok()   { echo "  ok    $*"; }
fail() { echo "  FAIL  $*"; fails=$((fails + 1)); }
expect_eq() { # expect_eq <what> <got> <want>
  if [[ "$2" == "$3" ]]; then ok "$1 = $3"; else fail "$1: got '$2', want '$3'"; fi
}

site_init() { # site_init <a|b>: the netbird database, the ledger, table t
  [[ "$(q "$1" postgres "SELECT 1 FROM pg_database WHERE datname = 'netbird';")" == 1 ]] \
    || q "$1" postgres "CREATE DATABASE netbird;"
  q "$1" netbird "SET client_min_messages = warning; CREATE EXTENSION IF NOT EXISTS spock;"
  docker exec -i "$PFX-$1" psql -U postgres -d netbird -v ON_ERROR_STOP=1 -q \
    -c "SET client_min_messages = warning;" -f - < "$LEDGER"
  q "$1" netbird "CREATE TABLE t (id int PRIMARY KEY, v text);"
}
site_spock() { # site_spock <a|b>: its Spock node; the ledger and t replicated
  q "$1" netbird "SELECT spock.node_create('site_$1', 'host=$PFX-$1 dbname=netbird user=replicator password=$PW');" >/dev/null
  q "$1" netbird "SELECT spock.repset_add_table('default', 'public.goat_hub_directives');" >/dev/null
  q "$1" netbird "SELECT spock.repset_add_table('default', 'public.t');" >/dev/null
}
subscribe() { # subscribe <subscriber> <provider>, as spock-mesh-peering does
  q "$1" netbird "SELECT spock.sub_create(subscription_name := 'sub_$2_to_$1',
      provider_dsn := 'host=$PFX-$2 dbname=netbird user=replicator password=$PW',
      replication_sets := ARRAY['default'], synchronize_data := false,
      forward_origins := ARRAY[]::text[]);" >/dev/null
}
status() { q "$1" netbird "SELECT status FROM spock.sub_show_status() WHERE subscription_name = '$2';" | tr -d '[:space:]'; }
wait_status() { # wait_status <site> <subscription> <status> [seconds] -> the last status read
  local st="" i
  for ((i = 0; i < ${4:-60}; i++)); do
    st="$(status "$1" "$2")"
    [[ "$st" == "$3" ]] && break
    sleep 1
  done
  echo "$st"
}
at_hub() { # at_hub <id>: 1 when t holds the row at the hub within 15 s, else 0
  local i
  for ((i = 0; i < 15; i++)); do
    [[ "$(q a netbird "SELECT count(*) FROM t WHERE id = $1;")" == 1 ]] && { echo 1; return; }
    sleep 1
  done
  echo 0
}
directive() { # directive <kind>: issued at the hub for site_b, then applied there
  q a netbird "INSERT INTO goat_hub_directives (kind, subject, body, actor) VALUES ('$1', 'site_b', '{}', 'restore-test');" >/dev/null
  HUB_DIRECTIVES_ENV_FILE="$WORK/directives.env" bash "$APPLIER" | sed 's/^/      [hub] /'
}
reseed_lost() { # the rebuild's first step for site_b from the hub -> "<exit> <first code printed>"
  local out rc=0
  rm -f "$WORK/reseed.json"
  out="$(python3 "$REPO/ops/scripts/spock-reseed.py" lost --journal "$WORK/reseed.json" \
    --node-psql "docker exec -i $PFX-b psql -U postgres" --site-psql "docker exec -i $PFX-a psql -U postgres" 2>&1)" || rc=$?
  echo "$rc $(grep -o 'GB-[0-9]*' <<<"$out" | head -1)"
}
cat > "$WORK/directives.env" <<EOF
HUB_DIRECTIVES_SITE=site_a
HUB_DIRECTIVES_HUB=site_a
HUB_DIRECTIVES_DBS=netbird
HUB_DIRECTIVES_KRATOS=
HUB_DIRECTIVES_TEXTFILE=
HUB_DIRECTIVES_POSTGRES=$PFX-a
HUB_DIRECTIVES_OWNER_REASSERT=false
EOF

ts_up
for s in a b; do site_init "$s"; site_spock "$s"; done
subscribe a b
subscribe b a
expect_eq "the hub's subscription from site_b" "$(wait_status a sub_b_to_a replicating)" replicating
expect_eq "site_b's subscription from the hub" "$(wait_status b sub_a_to_b replicating)" replicating
q b netbird "INSERT INTO t VALUES (1, 'before the sever');"
expect_eq "site_b's write before the sever, at the hub" "$(at_hub 1)" 1

echo "1. sever, a write while severed, restore with no rebuild"
directive sever_site
expect_eq "the hub's subscription from site_b after sever_site" "$(wait_status a sub_b_to_a disabled 15)" disabled
q b netbird "INSERT INTO t VALUES (2, 'while severed');"
expect_eq "the rebuild of the severed site_b" "$(reseed_lost)" "1 GB-682"
directive restore_site
expect_eq "the hub's subscription from site_b after restore_site" "$(wait_status a sub_b_to_a replicating)" replicating
q b netbird "INSERT INTO t VALUES (3, 'after the restore');"
expect_eq "site_b's write after the restore, at the hub" "$(at_hub 3)" 1
expect_eq "site_b's write while severed, at the hub" "$(q a netbird "SELECT count(*) FROM t WHERE id = 2;")" 0
got="$(reseed_lost)"
if [[ "$got" != *GB-682* ]]; then ok "the rebuild of the restored site_b is not refused for the sever ($got)"; else fail "the rebuild of the restored site_b: got '$got'"; fi

echo "2. sever, rebuild, re-seed from the hub, restore"
directive sever_site
expect_eq "the hub's subscription from site_b after sever_site" "$(wait_status a sub_b_to_a disabled 15)" disabled
docker rm -fv "$PFX-b" >/dev/null
docker run -d --name "$PFX-b" --network "$NET" -e POSTGRES_PASSWORD="$PW" "$IMAGE" \
  postgres -c config_file=/etc/postgresql/postgresql.conf -c cluster_name=site_b >/dev/null
ts_wait_ready "$PFX-b"
q b postgres "CREATE ROLE replicator WITH LOGIN SUPERUSER PASSWORD '$PW';"
docker exec --user root "$PFX-b" bash -c "echo 'host all replicator 0.0.0.0/0 scram-sha-256' >> /etc/postgresql/pg_hba.conf"
q b postgres "SELECT pg_reload_conf();" >/dev/null
site_init b
docker exec "$PFX-a" pg_dump -U postgres -d netbird --data-only -t public.t -t public.goat_hub_directives \
  | docker exec -i "$PFX-b" psql -U postgres -d netbird -v ON_ERROR_STOP=1 -q >/dev/null
site_spock b
subscribe b a
expect_eq "the rebuilt site_b's subscription from the hub" "$(wait_status b sub_a_to_b replicating)" replicating
expect_eq "the rebuild of the rebuilt, still severed site_b" "$(reseed_lost)" "1 GB-682"
directive restore_site
expect_eq "the hub's subscription from the rebuilt site_b after restore_site" "$(wait_status a sub_b_to_a replicating)" replicating
q b netbird "INSERT INTO t VALUES (4, 'after the rebuild');"
expect_eq "the rebuilt site_b's write, at the hub" "$(at_hub 4)" 1

if [[ "$fails" == 0 ]]; then
  echo "restore: all cases pass"
else
  echo "restore: $fails case(s) failed"
  exit 1
fi
