#!/usr/bin/env bash
# The hub's authorization of joins (ADR 1205 D9, ADR 1309, ADR 1311) on real
# Spock: four postgres-spock containers, the hub site_hub and the sites
# site_two, site_three and site_four, each with the netbird ledger
# (hub-authority/netbird.sql). The real tasks run: spock-mesh-peering's join
# check (tasks/join-check.yml), the hub's admit-site.yml and the applier
# (spock-hub-directives.sh) at the hub.
#
#   1. site_two is the hub's first peer: neither side has a subscription in
#      netbird, so the join is not checked (ADR 1311) and passes unadmitted.
#   2. site_three joins once the hub has a peer: refused (GB-646) until
#      admit-site.yml writes its admit_site at the hub and the hub's applier
#      records it applied; then it passes.
#   3. site_four, never admitted, is refused; site_three's admit_site does not
#      admit it. In a goatnet that names no hub (goatnet_hub_site empty), the
#      same join makes no check and passes (ADR 1205 D1).
#   4. sever_site of site_three at the hub: the applier disables the hub's
#      subscription from site_three and the hub no longer authorizes it;
#      restore_site enables it again and authorizes it.
#
# Each passed check is followed by the subscriptions both ways, as
# spock-mesh-peering creates them, so the next step sees the hub with peers.
#
# Usage (Linux Docker, ansible-core, CI):  IMAGE=postgres-spock:harness ./join-order.sh

set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../../../../.." && pwd)"
IMAGE="${IMAGE:?set IMAGE to a postgres-spock image}"
PFX="join-order-$$"
NET="$PFX-net"
PW=join-order-not-secret
LEDGER="$REPO/ops/postgres/spock/hub-authority/netbird.sql"
APPLIER="$REPO/ops/ansible/roles/spock-hub-directives/files/spock-hub-directives.sh"
SITES=(hub two three four)
WORK="$(mktemp -d)"

cleanup() {
  local s
  for s in "${SITES[@]}"; do docker rm -fv "$PFX-$s" >/dev/null 2>&1 || true; done
  docker network rm "$NET" >/dev/null 2>&1 || true
  rm -rf "$WORK"
}
trap cleanup EXIT

q() { # q <site> <sql>   in database netbird
  docker exec "$PFX-$1" psql -U postgres -d netbird -v ON_ERROR_STOP=1 -tAXq -c "$2"
}

docker network create "$NET" >/dev/null
for s in "${SITES[@]}"; do
  docker run -d --name "$PFX-$s" --network "$NET" -e POSTGRES_PASSWORD="$PW" "$IMAGE" \
    postgres -c config_file=/etc/postgresql/postgresql.conf -c cluster_name="site_$s" >/dev/null
done
for s in "${SITES[@]}"; do
  for _ in $(seq 1 90); do
    docker exec "$PFX-$s" pg_isready -h 127.0.0.1 -U postgres >/dev/null 2>&1 && break
    sleep 2
  done
  docker exec "$PFX-$s" pg_isready -h 127.0.0.1 -U postgres >/dev/null
done
for s in "${SITES[@]}"; do
  docker exec "$PFX-$s" psql -U postgres -v ON_ERROR_STOP=1 -q -c "CREATE ROLE replicator WITH LOGIN SUPERUSER PASSWORD '$PW';"
  docker exec --user root "$PFX-$s" bash -c "echo 'host all replicator 0.0.0.0/0 scram-sha-256' >> /etc/postgresql/pg_hba.conf"
  docker exec "$PFX-$s" psql -U postgres -tAXq -c "SELECT pg_reload_conf();" >/dev/null
  [[ "$(docker exec "$PFX-$s" psql -U postgres -tAXq -c "SELECT 1 FROM pg_database WHERE datname = 'netbird';")" == 1 ]] \
    || docker exec "$PFX-$s" psql -U postgres -v ON_ERROR_STOP=1 -q -c "CREATE DATABASE netbird;"
  q "$s" "SET client_min_messages = warning; CREATE EXTENSION IF NOT EXISTS spock;"
  docker exec -i "$PFX-$s" psql -U postgres -d netbird -v ON_ERROR_STOP=1 -q \
    -c "SET client_min_messages = warning;" -f - < "$LEDGER"
  q "$s" "SELECT spock.node_create('site_$s', 'host=$PFX-$s dbname=netbird user=replicator password=$PW');" >/dev/null
  q "$s" "SELECT spock.repset_add_table('default', 'public.goat_hub_directives');" >/dev/null
done
echo "  four sites up: netbird ledger, Spock node site_<name>"

# The subscriptions both ways between <site> and the hub, as spock-mesh-peering
# creates them, and both replicating.
subscribe() { # subscribe <site>
  local sub prov st
  for pair in "$1 hub" "hub $1"; do
    read -r sub prov <<<"$pair"
    q "$sub" "SELECT spock.sub_create(
        subscription_name := 'sub_site_${prov}_to_site_${sub}',
        provider_dsn      := 'host=$PFX-$prov dbname=netbird user=replicator password=$PW',
        replication_sets  := ARRAY['default'],
        synchronize_data  := false,
        forward_origins   := ARRAY[]::text[]);" >/dev/null
  done
  for pair in "$1 hub" "hub $1"; do
    read -r sub prov <<<"$pair"
    st=""
    for _ in $(seq 1 60); do
      st=$(q "$sub" "SELECT status FROM spock.sub_show_status() WHERE subscription_name = 'sub_site_${prov}_to_site_${sub}';" | tr -d '[:space:]')
      [[ "$st" == replicating ]] && break
      sleep 1
    done
    [[ "$st" == replicating ]] || { echo "::error::sub_site_${prov}_to_site_${sub} is '$st'"; exit 1; }
  done
}

# The inventory the plays run against: each site a local host whose Postgres
# container is its own, the hub in its own group.
{
  echo "[hub_hosts]"
  echo "hub ansible_connection=local spock_mesh_postgres_container=$PFX-hub"
  echo "[sites]"
  for s in two three four; do echo "$s ansible_connection=local spock_mesh_postgres_container=$PFX-$s"; done
} > "$WORK/inventory.ini"
printf '[defaults]\n' > "$WORK/ansible.cfg"
cat > "$WORK/join-check.yml" <<'EOF'
---
- name: join check at one site, its one peer the hub
  hosts: "{{ joiner }}"
  gather_facts: false
  vars:
    spock_mesh_local_node_name: "site_{{ joiner }}"
    spock_db:
      name: netbird
    spock_mesh_target_peers:
      - inventory_hostname: hub
        node_name: site_hub
  tasks:
    - name: The join check
      ansible.builtin.include_role:
        name: spock-mesh-peering
        tasks_from: join-check.yml
EOF
HUB_SITE=site_hub   # goatnet_hub_site for the plays; empty is a goatnet that names no hub
play() { # play <log> <playbook> [ansible-playbook args...]
  local log="$1" pb="$2"; shift 2
  (cd "$WORK" && env ANSIBLE_CONFIG="$WORK/ansible.cfg" ANSIBLE_ROLES_PATH="$REPO/ops/ansible/roles" \
     ANSIBLE_LOCALHOST_WARNING=False ANSIBLE_NOCOLOR=1 \
     ansible-playbook -i inventory.ini "$pb" -e "goatnet_hub_site=$HUB_SITE" -e ansible_become=false "$@") > "$log" 2>&1
}

fails=0
ok()   { echo "  ok    $*"; }
fail() { echo "  FAIL  $*"; fails=$((fails + 1)); }
# join <site> <pass|refused> <what>
join() {
  local log="$WORK/join-$1-$RANDOM.log" rc=0
  play "$log" join-check.yml -e joiner="$1" || rc=$?
  if [[ "$2" == pass && "$rc" == 0 ]]; then
    ok "$3: the join check passes"
  elif [[ "$2" == refused && "$rc" != 0 ]] && grep -q 'GB-646' "$log"; then
    ok "$3: the join check refuses (GB-646)"
  else
    fail "$3: rc $rc, want $2"; sed -n '1,120p' "$log"
  fi
}
expect_eq() { # expect_eq <what> <got> <want>
  if [[ "$2" == "$3" ]]; then ok "$1 = $3"; else fail "$1: got '$2', want '$3'"; fi
}

cat > "$WORK/directives-hub.env" <<EOF
HUB_DIRECTIVES_SITE=site_hub
HUB_DIRECTIVES_HUB=site_hub
HUB_DIRECTIVES_DBS=netbird
HUB_DIRECTIVES_KRATOS=
HUB_DIRECTIVES_TEXTFILE=
HUB_DIRECTIVES_POSTGRES=$PFX-hub
HUB_DIRECTIVES_OWNER_REASSERT=false
EOF
apply_at_hub() {
  HUB_DIRECTIVES_ENV_FILE="$WORK/directives-hub.env" bash "$APPLIER" | sed "s/^/      [hub] /"
}
authorized() { q hub "SELECT goat_hub_authorized('$1');"; }
sub_status() { q hub "SELECT status FROM spock.sub_show_status() WHERE subscription_name = '$1';" | tr -d '[:space:]'; }

echo "1. the hub's first peer"
join two pass "site_two, first join, not admitted"
subscribe two

echo "2. a site joins once the hub has a peer"
join three refused "site_three, not admitted"
expires="$(q hub "SELECT to_char((now() + interval '1 day') AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS\"+00:00\"');")"
rc=0
play "$WORK/admit-three.log" "$REPO/ops/ansible/admit-site.yml" -e admit_site_group=hub_hosts \
  -e admit_site_node=site_three -e "admit_site_reason=join-order scenario" \
  -e "admit_site_expires=$expires" -e admit_site_actor=join-order || rc=$?
if [[ "$rc" == 0 ]] && grep -q 'admit_site .* for site_three until' "$WORK/admit-three.log"; then
  ok "admit-site.yml writes site_three's admit_site at the hub"
else
  fail "admit-site.yml: rc $rc"; sed -n '1,80p' "$WORK/admit-three.log"
fi
join three refused "site_three, admitted at the hub, not yet applied there"
apply_at_hub
expect_eq "the hub authorizes site_three" "$(authorized site_three)" t
join three pass "site_three, admitted and applied at the hub"
subscribe three

echo "3. a site never admitted"
expect_eq "the hub authorizes site_four" "$(authorized site_four)" f
join four refused "site_four, not admitted (site_three's admit_site is not its)"
HUB_SITE=""
join four pass "site_four, not admitted, in a goatnet that names no hub"
HUB_SITE=site_hub

echo "4. sever and restore at the hub"
q hub "INSERT INTO goat_hub_directives (kind, subject, body, actor) VALUES ('sever_site', 'site_three', '{}', 'join-order');" >/dev/null
apply_at_hub
expect_eq "the hub's subscription from site_three after sever_site" "$(sub_status sub_site_three_to_site_hub)" disabled
expect_eq "the hub authorizes site_three after sever_site" "$(authorized site_three)" f
expect_eq "the hub's subscription from site_two after site_three's sever" "$(sub_status sub_site_two_to_site_hub)" replicating
q hub "INSERT INTO goat_hub_directives (kind, subject, body, actor) VALUES ('restore_site', 'site_three', '{}', 'join-order');" >/dev/null
apply_at_hub
st=""
for _ in $(seq 1 30); do
  st="$(sub_status sub_site_three_to_site_hub)"
  [[ "$st" == replicating ]] && break
  sleep 1
done
expect_eq "the hub's subscription from site_three after restore_site" "$st" replicating
expect_eq "the hub authorizes site_three after restore_site" "$(authorized site_three)" t

if [[ "$fails" == 0 ]]; then
  echo "join-order: all cases pass"
else
  echo "join-order: $fails case(s) failed"
  exit 1
fi
