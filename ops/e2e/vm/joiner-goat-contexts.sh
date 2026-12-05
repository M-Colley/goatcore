#!/usr/bin/env bash
# joiner-goat-contexts.sh <goatnet> <joining-site>
#
# The goat contexts a joining site's acceptance needs on the laptop, as tutorial 2's
# checkpoint 2 has an operator install them: one per site, named after the site, from
# ops/scripts/create-founder-identity.sh. goat-xsite-roundtrip publishes through one
# site's router and listens on the other's.
#
# The script points a context at the site's goatlite_host. The VM harness keeps a
# joining site's goatlite_host at the founder's machine (its resolver, STUN and
# registry), and the site's router binds its node's mesh address, mesh_ip_a, which
# join-node records in the site's group_vars at phase 10. So the joining site's
# context is pointed at that router here, and a session must open there. Run from
# the checkout's root on the laptop.
set -euo pipefail
[ $# -eq 2 ] || { echo "usage: joiner-goat-contexts.sh <goatnet> <joining-site>" >&2; exit 2; }
net=$1 site=$2
vars="ops/ansible/group_vars/${site}_hosts/vars.yml"
addr="$(sed -n 's/^mesh_ip_a:[[:space:]]*"\{0,1\}\([0-9.]*\)"\{0,1\}[[:space:]]*\(#.*\)\{0,1\}$/\1/p' "$vars" 2>/dev/null | tail -1)"
[ -n "$addr" ] || { echo "joiner-goat-contexts: no mesh_ip_a recorded for $site in $vars (join-node records it at phase 10)" >&2; exit 1; }
ctx_root="${GOAT_PROFILE_DIR:-$HOME/.goat}/contexts"

bash ops/scripts/create-founder-identity.sh "$net"
bash ops/scripts/create-founder-identity.sh "$site"

profile="$ctx_root/$site/profile.toml"
[ -f "$profile" ] || { echo "joiner-goat-contexts: no $profile after create-founder-identity.sh $site" >&2; exit 1; }
sed -i.bak -e "s|^router_endpoint = .*|router_endpoint = \"tls/$addr:7447\"|" "$profile" && rm -f "$profile.bak"
echo "context $site: router_endpoint tls/$addr:7447, the site's own router"

status="$(goat --context "$site" status --json --timeout 20 2>/dev/null || true)"
if printf '%s' "$status" | grep -q '"session":{"ok":true'; then
  echo "verified: goat --context $site status opens an mTLS session to $addr:7447"
else
  echo "joiner-goat-contexts: goat --context $site opened no session at $addr:7447" >&2
  exit 3
fi
