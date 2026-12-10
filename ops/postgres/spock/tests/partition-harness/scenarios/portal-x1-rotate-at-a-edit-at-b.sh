# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row P6. Rule X1: a credential rotated while another site edits its holder.
# Pass beyond the common conditions (inventory §10, "Old key refused at both
# sites"): while cut off, A rotates an org's API key and B renames the same
# org; B's portal refuses the rename (409 not_owner_site, naming site_a) and
# B's row is unchanged; after heal the old key is accepted at neither site, the
# new key at both, and the org keeps its name at both.
#
# Driven by: SQL in the shape of the registry's UpdateVendorAPIKey (the write
# behind POST /api/orgs/{vendor}/rotate) at A, portal_rotate_api_key at schema
# version 5 and later: a new vendor_api_keys row, and a goat_revocations row
# for each older key; and at B the portal's own route PATCH /api/orgs/{vendor}
# (reg_api), whose write the store refuses at a site that does not own the org
# (vendors.owner_site, registry schema version 17). A key is accepted when its
# digest names a live key (portal_vendor_ids_for_digest), as
# VendorByAPIKeySHA256 looks it up.

V="h$(xid | cut -c1-9)"
OLD="$(xid)$(xid)"
NEW="$(xid)$(xid)"
# B writes nothing, and A's rotation touches the key rows, not the org row.
EXPECT=""

accepted() { # accepted <site> <digest>  -> orgs that key opens at that site
  reg "$1" "SELECT count(*) FROM portal_vendor_ids_for_digest('$2');"
}
name_at() { reg "$1" "SELECT display_name FROM vendors WHERE prefix = '$V';"; }

seed() {
  reg_sites; reg_org a "$V"
  reg a "SELECT portal_rotate_api_key('$V', '', '$OLD');" > /dev/null
}
write_a() { reg a "SELECT portal_rotate_api_key('$V', '', '$NEW');" > /dev/null; }
write_b() {
  sleep 1
  reg_api b PATCH "/api/orgs/$V" '{"display_name": "edited at b"}' > "$SCRATCH/b"
  name_at b > "$SCRATCH/b.name"
}

check() {
  local s
  expect_eq "b: B's rename" "$(cat "$SCRATCH/b")" "409 not_owner_site"
  expect_eq "b: the refusal names the owner" "$(grep -c 'site site_a' "$SCRATCH/reg_api.message")" 1
  expect_eq "b: the org's name at B after its refused rename" "$(cat "$SCRATCH/b.name")" "$V"
  for s in a b; do
    expect_eq "$s: orgs the old key opens" "$(accepted "$s" "$OLD")" 0
    expect_eq "$s: orgs the new key opens" "$(accepted "$s" "$NEW")" 1
    expect_eq "$s: the org's name" "$(name_at "$s")" "$V"
  done
}
