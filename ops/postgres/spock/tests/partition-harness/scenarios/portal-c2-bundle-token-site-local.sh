# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Rows P7 and P34, design island-mode-multi-writer.md §3.2: an org's bundle
# download token stays at the site that minted the bundle.
# Pass beyond the common conditions: A holds the token in portal_bundle_tokens,
# a table no replication set carries (schema version 27); no vendors or slots
# row at either site holds it; B's database holds it in no table, while cut
# off or after heal; B holds the org row with the bundle's path; and the link
# opens at A and not at B.
#
# Driven by: SQL in the shape of MarkBundle
# (ops/goat-zenoh-portal/internal/registry/registry.go) at schema version 27,
# all before the cut, so B holds A's org row: A registers an approved org,
# stamps the bundle's path and mint time on it and records the token in
# portal_bundle_tokens, in one transaction. The link is opened in the shape of
# LookupBundle. The token is made in the run's scratch directory and is never
# printed.

ORG="p34tok$(xid | cut -c1-8)"
EXPECT=""

seed() {
  (umask 077; xid > "$SCRATCH/token")
  local t; t="$(cat "$SCRATCH/token")"
  reg_org a "$ORG"
  reg a "BEGIN;
         UPDATE vendors SET bundle_token = NULL, bundle_path = '/srv/bundles/$ORG.tar.gz', bundle_minted_at = $(now_s)
          WHERE id = portal_org_id_held('$ORG');
         INSERT INTO portal_bundle_tokens (vendor_id, bundle_token)
         SELECT id, '$t' FROM vendors WHERE id = portal_org_id_held('$ORG')
         ON CONFLICT (vendor_id) DO UPDATE SET bundle_token = EXCLUDED.bundle_token;
         COMMIT;" > /dev/null
}
holding_at() { # holding_at <site>  -> "<vendors rows> <slots rows> <portal_bundle_tokens rows>" holding the token
  local t; t="$(cat "$SCRATCH/token")"
  [[ -n "$t" ]] || { echo "no token made"; return; }
  reg "$1" "SELECT (SELECT count(*) FROM vendors v WHERE strpos(row_to_json(v)::text, '$t') > 0)
             || ' ' || (SELECT count(*) FROM slots s WHERE strpos(row_to_json(s)::text, '$t') > 0)
             || ' ' || (SELECT count(*) FROM portal_bundle_tokens b WHERE b.bundle_token = '$t');"
}
opens_at() { # opens_at <site>  -> the bundle path the link opens, or "not found"
  local t; t="$(cat "$SCRATCH/token")"
  reg "$1" "SELECT coalesce((SELECT v.bundle_path FROM vendors v JOIN portal_bundle_tokens b ON b.vendor_id = v.id
                              WHERE v.id = portal_org_id_held('$ORG') AND b.bundle_token = '$t'), 'not found');"
}
write_b() { holding_at b > "$SCRATCH/b-cut"; }

check() {
  local s
  expect_eq "a: rows holding the token (vendors, slots, portal_bundle_tokens)" "$(holding_at a)" "0 0 1"
  expect_eq "b: rows holding the token while cut off" "$(cat "$SCRATCH/b-cut")" "0 0 0"
  expect_eq "b: rows holding the token after heal" "$(holding_at b)" "0 0 0"
  for s in a b; do
    expect_eq "$s: the org's bundle path after heal" \
      "$(reg "$s" "SELECT bundle_path FROM vendors WHERE prefix = '$ORG';")" "/srv/bundles/$ORG.tar.gz"
  done
  expect_eq "a: the link opens" "$(opens_at a)" "/srv/bundles/$ORG.tar.gz"
  expect_eq "b: the link opens" "$(opens_at b)" "not found"
}
