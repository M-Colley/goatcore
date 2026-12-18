#!/usr/bin/env bash
# A goatnet that declares goatnet_rung: prod refuses a development CA (GB-696):
# ops/ansible/tasks/assert-production-ca.yml, which the portal role and the
# onboarding and wg-cp0 plays include before they sign.
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
printf 'site_id: meadow\ngoatnet_rung: prod\n' > "$TMP/prod.yml"
printf 'site_id: meadow\ngoatnet_rung: dev\n' > "$TMP/dev.yml"
mkdir -p "$TMP/gv/river_hosts"
printf 'goatnet_rung: prod\n' > "$TMP/gv/river_hosts/vars.yml"
printf 'site_id: meadow\ngoatnet_founder: false\njoin_founder_site: river\n' > "$TMP/joiner.yml"
printf 'site_id: meadow\n' > "$TMP/norung.yml"
fails=0

case_() {  # case_ <want: pass|fail> <grep for> <label> <extra-vars json>
  local want="$1" expect="$2" label="$3" vars="$4" out rc
  set +e
  out="$(ansible-playbook -i localhost, --connection local "$DIR/playbook.yml" -e "$vars" 2>&1)"
  rc=$?
  set -e
  if { [ "$want" = pass ] && [ "$rc" -eq 0 ]; } || { [ "$want" = fail ] && [ "$rc" -ne 0 ]; }; then
    if printf '%s' "$out" | grep -q -- "$expect"; then echo "  ok   $label"; return; fi
  fi
  echo "  FAIL $label (rc=$rc)"; printf '%s\n' "$out" | tail -8; fails=$((fails + 1))
}

case_ fail "GB-696" "prod refuses a dev- CA" '{"goatnet_rung":"prod","ca":"dev-meadow-ca"}'
case_ fail "key is a file" "prod refuses a CA whose key is a file, whatever its id" '{"goatnet_rung":"prod","ca":"meadow-ca","key_in_file":true}'
case_ pass "rung=prod" "prod accepts a CA held in hardware" '{"goatnet_rung":"prod","ca":"meadow-ca","key_in_file":false}'
case_ fail "not one of dev, preprod" "a misspelled rung is refused" '{"goatnet_rung":"production","ca":"meadow-ca","key_in_file":false}'
for r in dev preprod lab; do
  case_ pass "rung=$r" "$r accepts a dev- CA" "{\"goatnet_rung\":\"$r\",\"ca\":\"dev-meadow-ca\"}"
done
case_ pass "rung=" "a goatnet with no rung is not checked" '{"ca":"dev-meadow-ca"}'
case_ fail "GB-696" "a play on localhost reads prod from the site's vars.yml" "{\"ca\":\"dev-meadow-ca\",\"site_vars\":\"$TMP/prod.yml\"}"
case_ pass "rung=dev" "and dev from it" "{\"ca\":\"dev-meadow-ca\",\"site_vars\":\"$TMP/dev.yml\"}"
case_ pass "rung=" "a site with no vars.yml is not checked" "{\"ca\":\"dev-meadow-ca\",\"site_vars\":\"$TMP/none.yml\"}"
case_ fail "GB-696" "a site's vars.yml wins over a rung from all.yml" "{\"goatnet_rung\":\"dev\",\"ca\":\"dev-meadow-ca\",\"site_vars\":\"$TMP/prod.yml\"}"
case_ fail "GB-696" "a site's vars.yml without a rung takes prod from all.yml" "{\"goatnet_rung\":\"prod\",\"ca\":\"dev-meadow-ca\",\"site_vars\":\"$TMP/norung.yml\"}"
case_ fail "GB-696" "a joining site with no rung takes its founder's prod" "{\"ca\":\"dev-meadow-ca\",\"site_vars\":\"$TMP/joiner.yml\",\"group_vars_dir\":\"$TMP/gv\"}"
case_ fail "GB-696" "and so does a host play's joining site" "{\"goatnet_founder\":false,\"join_founder_site\":\"river\",\"ca\":\"dev-meadow-ca\",\"group_vars_dir\":\"$TMP/gv\"}"
case_ pass "rung=" "a joining site whose founder declares none is not checked" "{\"ca\":\"dev-meadow-ca\",\"site_vars\":\"$TMP/joiner.yml\",\"group_vars_dir\":\"$TMP/none\"}"

[ "$fails" -eq 0 ] || { echo "production CA check FAILED ($fails)"; exit 1; }
echo "production CA check OK"
