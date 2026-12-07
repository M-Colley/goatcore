#!/usr/bin/env bash
# spock-mesh-peering refuses (GB-622) a goatnet whose spock_mesh_databases
# names goat_admin while a site keeps the admin stores in their own databases
# (admin_stores_shared_database false or unset): ADR 1296 rollout step 5.
# Localhost only; each case writes an inventory of two sites, here and peer.
set -u
cd "$(dirname "$0")" || exit 1
export ANSIBLE_LOCALHOST_WARNING=False ANSIBLE_INVENTORY_UNPARSED_WARNING=False
fail=0
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
# case_ <name> <want 0|GB-622> <databases JSON> <here flag|unset> <peer flag|unset>
case_() {
  local inv="$tmp/$1.ini" rc h="" p=""
  [[ "$4" == unset ]] || h=" admin_stores_shared_database=$4"
  [[ "$5" == unset ]] || p=" admin_stores_shared_database=$5"
  printf '[sites]\nhere ansible_connection=local%s\npeer ansible_connection=local%s\n' "$h" "$p" > "$inv"
  ansible-playbook -i "$inv" playbook.yml -e "{\"spock_mesh_databases\": $3}" > "$tmp/$1.log" 2>&1
  rc=$?
  if { [[ "$2" == 0 ]] && [[ "$rc" == 0 ]]; } \
     || { [[ "$2" == GB-622 ]] && [[ "$rc" != 0 ]] && grep -q 'GB-622: spock_mesh_databases names goat_admin' "$tmp/$1.log"; }; then
    echo "  ok   $1 (rc $rc)"
  else
    echo "  FAIL $1 (rc $rc, want $2)"; sed -n '1,80p' "$tmp/$1.log"; fail=1
  fi
}
ADMIN='[{"name": "netbird"}, {"name": "goat_admin"}]'
NETBIRD='[{"name": "netbird"}]'
case_ every-site-on-goat-admin     0      "$ADMIN"   true  true
case_ peer-on-old-databases        GB-622 "$ADMIN"   true  false
case_ peer-flag-unset              GB-622 "$ADMIN"   true  unset
case_ here-on-old-databases        GB-622 "$ADMIN"   false true
case_ goat-admin-not-replicated    0      "$NETBIRD" true  false
case_ old-goatnet-not-replicated   0      "$NETBIRD" unset unset
# The message names the site on the old databases.
grep -q 'own databases (admin_stores_shared_database false or unset): peer\.' "$tmp/peer-on-old-databases.log" \
  || { echo "  FAIL the refusal does not name the peer"; fail=1; }
# The message names both fixes.
grep -q 'admin-stores-merge/drive.sh' "$tmp/peer-on-old-databases.log" \
  && grep -q 'admin_stores_shared_database: true' "$tmp/peer-on-old-databases.log" \
  && grep -q 'take goat_admin out of spock_mesh_databases' "$tmp/peer-on-old-databases.log" \
  || { echo "  FAIL the refusal does not name the fix"; fail=1; }
# The refusal runs before anything is changed on a peer: main.yml includes it
# before the remote-side replicator role task.
m=../../tasks/main.yml
r=$(grep -n 'include_tasks: goat-admin-sites.yml' "$m" | cut -d: -f1)
w=$(grep -n 'remote-side: ensure replicator role exists on each peer' "$m" | cut -d: -f1)
if [[ -n "$r" && -n "$w" && "$r" -lt "$w" ]]; then echo "  ok   refused before the peers' replicator role (main.yml $r < $w)"
else echo "  FAIL main.yml includes goat-admin-sites.yml (line ${r:-none}) after the peers' replicator role (line ${w:-none})"; fail=1; fi
if [[ "$fail" == 0 ]]; then echo "spock-mesh-peering goat-admin-sites: PASS"; else echo "spock-mesh-peering goat-admin-sites: FAIL"; fi
exit "$fail"
