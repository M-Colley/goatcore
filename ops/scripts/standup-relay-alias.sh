#!/bin/bash
# standup-relay-alias.sh <site> — stand-up phase 7: name the relay inventory's
# hosts goat_relay_hosts, the group goat-relay-colocated.yml deploys to.
#
# The relay inventory inventory/hosts-<site>.ini (generate-relays.sh, phase 5)
# puts the relay hosts in the group relay-server.yml targets. The alias
# inventory/<site>-goat-relay-alias.ini makes that group the children of
# goat_relay_hosts, so the goat-relay plays reach the same hosts.
#
#   - an alias the overlay already keeps is kept as it is;
#   - a relay inventory that declares its own [goat_relay_hosts] group is
#     refused: which hosts carry the relay is then the overlay's choice, made
#     in its alias (an empty file keeps that group alone);
#   - otherwise the one-line alias is written.
#
# Both stand-up avenues run this script: goatbuilder standup and
# ops/scripts/goat-standup.sh.
set -eu

site="${1:?usage: standup-relay-alias.sh <site>}"
cd "$(dirname "$0")/../ansible"
alias="inventory/$site-goat-relay-alias.ini"
hosts="inventory/hosts-$site.ini"

if [ -f "$alias" ]; then
  echo "kept: $alias"
  exit 0
fi
if grep -q '^\[goat_relay_hosts\]' "$hosts" 2>/dev/null; then
  echo "$hosts declares its own [goat_relay_hosts] group: write $alias to say which hosts carry the relay (an empty file keeps that group alone)" >&2
  exit 1
fi
printf '[goat_relay_hosts:children]\nrelay_servers\n' > "$alias" # oss-allow: shared relay inventory group name, as relay-server.yml:34
echo "wrote: $alias"
