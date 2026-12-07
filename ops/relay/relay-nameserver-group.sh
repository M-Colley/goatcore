#!/usr/bin/env bash
# relay-nameserver-group.sh <mgmt_url> <ns_group_prefix> <domain> <relay_ip>...
#
# Points NetBird's <prefix>-mesh-dns nameserver group at the VPS relays'
# dnsmasq (deploy-relay.sh, step 5). An existing group (any whose name holds
# the prefix) is updated by its id; when there is none, one is created.
#
# Class 5 (docs/design/island-mode-multi-writer.md section 3; write inventory
# N17): NetBird assigns a created group's id, so two sites that each create it
# leave two after the heal. Before a create this script runs
# ops/ansible/netbird-class5-check.yml against the management site
# (RELAY_SITE_INVENTORY, RELAY_SITE_GROUP), which reads the site's Spock state
# on its primary and writes nothing there; on a goatnet of more than one site
# the create runs only at the hub, while it replicates. Otherwise, or when the
# site is not named, it refuses with GB-560 before any write. An update of an
# existing group runs at any site.
#
# Env: NETBIRD_API_TOKEN (required); RELAY_SITE_INVENTORY and RELAY_SITE_GROUP
# (for a create).
# Exit: 0 configured; 1 an API call failed; 2 refused (GB-560).
set -uo pipefail

if [ $# -lt 4 ]; then
  echo "usage: relay-nameserver-group.sh <mgmt_url> <ns_group_prefix> <domain> <relay_ip>..." >&2
  exit 1
fi
mgmt_url=$1
prefix=$2
domain=$3
shift 3
REPO_DIR="$(cd "$(dirname "$0")/../.." && pwd)"
: "${NETBIRD_API_TOKEN:?NETBIRD_API_TOKEN is required}"

log() { echo "[$(date +%H:%M:%S)] $*"; }
err() { echo "[$(date +%H:%M:%S)] ERROR: $*" >&2; }
api() { # api <METHOD> <path> [body]
  if [ $# -ge 3 ]; then
    curl -sk -X "$1" -H "Authorization: Token $NETBIRD_API_TOKEN" -H "Content-Type: application/json" \
      "$mgmt_url/api$2" -d "$3"
  else
    curl -sk -X "$1" -H "Authorization: Token $NETBIRD_API_TOKEN" "$mgmt_url/api$2"
  fi
}

ns_entries=""
comma=""
for ip in "$@"; do
  ns_entries="${ns_entries}${comma}{\"ip\":\"$ip\",\"ns_type\":\"udp\",\"port\":53}"
  comma=","
done

all_group_id=$(api GET /groups 2>/dev/null \
  | python3 -c "import sys,json; groups=json.load(sys.stdin); print(next(g['id'] for g in groups if g['name']=='All'))" 2>/dev/null)
if [ -z "$all_group_id" ]; then
  err "Could not find 'All' group ID — configure nameserver group manually"
  exit 1
fi

# A read that fails is not "no group": the create path on it would add a
# second group beside the one it missed. curl -f fails on an HTTP error; the
# answer must be a list of groups, each with a name.
if ! listing=$(curl -skf -H "Authorization: Token $NETBIRD_API_TOKEN" "$mgmt_url/api/dns/nameservers" 2>&1) \
  || ! existing=$(printf '%s' "$listing" | PREFIX="$prefix" python3 -c "
import os,sys,json
groups=json.load(sys.stdin)
if not isinstance(groups, list) or not all(isinstance(g, dict) and isinstance(g.get('name'), str) for g in groups):
    sys.exit(1)
p=os.environ['PREFIX'].lower()
matches=[g for g in groups if p in g['name'].lower()]
print(matches[0]['id'] if matches else '')
" 2>/dev/null); then
  err "cannot read the existing nameserver groups (GET $mgmt_url/api/dns/nameservers), so this run neither updates nor creates one. Nothing was written."
  exit 1
fi

payload="{
  \"name\": \"${prefix}-mesh-dns\",
  \"description\": \"Mesh DNS — resolves *.${domain} via VPS relay dnsmasq.\",
  \"nameservers\": [$ns_entries],
  \"domains\": [\"${domain}\", \"${domain#*.}\"],
  \"groups\": [\"$all_group_id\"],
  \"enabled\": true,
  \"primary\": false,
  \"search_domains_enabled\": true
}"

if [ -n "$existing" ]; then
  log "Updating existing nameserver group ($existing)..."
  result=$(api PUT "/dns/nameservers/$existing" "$payload" 2>&1)
else
  # A create: only at the hub, while it replicates (class 5).
  if [ -z "${RELAY_SITE_GROUP:-}" ] || [ -z "${RELAY_SITE_INVENTORY:-}" ]; then
    err "GB-560: no ${prefix}-mesh-dns nameserver group exists, and creating one is checked against the management site first: set RELAY_SITE_INVENTORY (its ansible inventory) and RELAY_SITE_GROUP (its hosts group). Nothing was written."
    exit 2
  fi
  out=$(mktemp "${TMPDIR:-/tmp}/relay-class5.XXXXXX")
  if ! (cd "$REPO_DIR/ops/ansible" && ansible-playbook -i "$RELAY_SITE_INVENTORY" netbird-class5-check.yml \
        -e "class5_hosts_group=$RELAY_SITE_GROUP" -e "class5_out=$out" >/dev/null 2>&1); then
    rm -f "$out"
    err "GB-560: the class 5 check of $RELAY_SITE_GROUP did not run (ops/ansible/netbird-class5-check.yml), so no nameserver group is created. Nothing was written."
    exit 2
  fi
  why=$(python3 -c "import json,sys; v=json.load(open(sys.argv[1])); print(v['why'] if v.get('refuse') else '')" "$out")
  rm -f "$out"
  if [ -n "$why" ]; then
    err "GB-560: $why, so this run creates no NetBird nameserver group (${prefix}-mesh-dns; NetBird assigns its id). Nothing was written. Run it at the hub once every site replicates again; an update of an existing group runs at any site."
    exit 2
  fi
  log "Creating nameserver group..."
  result=$(api POST /dns/nameservers "$payload" 2>&1)
fi

if echo "$result" | python3 -c "import sys,json; json.load(sys.stdin)['id']" >/dev/null 2>&1; then
  log "Nameserver group configured ($(echo "$result" | python3 -c "import sys,json; ns=json.load(sys.stdin)['nameservers']; print(f'{len(ns)} servers')"))"
  exit 0
fi
err "Nameserver group config failed: $result"
exit 1
