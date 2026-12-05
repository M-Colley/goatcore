#!/usr/bin/env bash
# joiner-goat-contexts.sh <goatnet> <joining-site> <joining-site's router address>
#
# The goat contexts a joining site's acceptance needs on the laptop, as tutorial 2's
# checkpoint 2 has an operator install them: one per site, named after the site, from
# ops/scripts/create-founder-identity.sh. goat-xsite-roundtrip publishes through one
# site's router and listens on the other's.
#
# The script points a context at the site's goatlite_host. The VM harness keeps a
# joining site's goatlite_host at the founder's machine (its resolver, STUN and
# registry) and binds the site's router to the site's node (zenoh_listen_host_override),
# so the joining site's context is pointed at that router here, and a session must
# open there. Run from the checkout's root on the laptop.
set -euo pipefail
[ $# -eq 3 ] || { echo "usage: joiner-goat-contexts.sh <goatnet> <joining-site> <router address>" >&2; exit 2; }
net=$1 site=$2 addr=$3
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
