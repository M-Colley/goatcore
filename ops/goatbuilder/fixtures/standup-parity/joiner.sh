#!/usr/bin/env bash
# joiner.sh — declare, in a scratch tree of the fixture, a joining internet site
# beside the fixture's founder, so the standup parity gate compares a joiner's
# plan too: its mesh DNS replica and nameserver group (ADR 1235), written
# through the founder's management, or at the goatnet's hub when one is named
# (class 5, GB-560).
#
# usage: joiner.sh <scratch tree> [hub|no-hub]
#   hub     the joining site names the founder as the goatnet's hub (the default)
#   no-hub  it names none
# Then: parity-standup.sh <goatbuilder> zagros_dev:beta
set -euo pipefail
T="${1:?scratch tree}"; MODE="${2:-hub}"
case "$MODE" in hub|no-hub) ;; *) echo "joiner.sh: mode is hub or no-hub, not '$MODE'" >&2; exit 2 ;; esac
gv="$T/ops/ansible/group_vars"

# The deployment: the fixture's founder and one joiner of it.
cfg="$T/ops/goatbuilder/goatbuilder.yaml"
grep -q '^      - name: beta$' "$cfg" || python3 - "$cfg" <<'PY'
import sys
p = sys.argv[1]
s = open(p).read()
old = "      - name: zagros-dev\n        role: founder\n        classes:\n          core: {}\n"
assert s.count(old) == 1, "the fixture's founder site block changed; update joiner.sh"
s = s.replace(old, old + "      - name: beta\n        role: joiner\n        joins: zagros-dev\n        classes:\n          core: {}\n")
open(p, "w").write(s)
PY

mkdir -p "$gv/zagros_dev_hosts" "$gv/beta_hosts" "$T/ops/dns/zagros-dev"
cat > "$gv/zagros_dev_hosts/vars.yml" <<'YAML'
site_id: zagros-dev
goatnet_founder: true
site_dns_zone: zagros-dev.example.org
public_mgmt_fqdn: netbird.zagros-dev.example.org
YAML
{
  printf 'site_id: beta\ngoatnet_founder: false\njoin_founder_site: zagros-dev\n'
  printf 'dashboard_cert_delivery_mode: acme\n'
  [ "$MODE" = hub ] && printf 'goatnet_hub_site: zagros_dev\n'
  true
} > "$gv/beta_hosts/vars.yml"
# The goatnet's mesh zone, as generate-mesh-hosts.py writes it.
printf '192.0.2.10 isitup.zagros-dev.example.org\n' > "$T/ops/dns/zagros-dev/mesh-hosts"
echo "joiner.sh: beta joins zagros-dev ($MODE) in $T"
