# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row P6. Rule X1: a credential stored in a column and rotated in place.
# Pass beyond the common conditions (inventory §10, "Old key refused at both
# sites"): while cut off, A rotates an org's API key and B renames the same
# org; after heal the old key is accepted at neither site and the new key at
# both.
#
# Driven by: SQL in the shape of the registry's UpdateVendorAPIKey (the write
# behind POST /api/orgs/{vendor}/rotate) at A, and UpdateVendorDisplayName at B
# (ops/goat-zenoh-portal/internal/registry/registry.go). The portal's own
# handlers are not exercised. A key is accepted when an org's api_key_sha256 is
# its digest, as resolvePrincipal looks it up. The design's insert-only
# vendor_api_keys table (rule X1) is not built; when it is, this scenario moves
# to it.

V="h$(xid | cut -c1-9)"
OLD="$(xid)$(xid)"
NEW="$(xid)$(xid)"
# Only B logs the conflict: A applies B's later row as it arrives.
EXPECT="b portal_registry resolution vendors update_update:keep_local 1"

accepted() { # accepted <site> <digest>  -> orgs that key opens at that site
  reg "$1" "SELECT count(*) FROM vendors WHERE api_key_sha256 = '$2';"
}

seed() {
  reg_org a "$V"
  reg a "UPDATE vendors SET api_key_sha256 = '$OLD' WHERE prefix = '$V';"
}
write_a() { reg a "UPDATE vendors SET api_key_hash = 'rotated', api_key_sha256 = '$NEW' WHERE prefix = '$V';"; }
write_b() { sleep 1; reg b "UPDATE vendors SET display_name = 'renamed at b' WHERE prefix = '$V';"; }

check() {
  local s
  for s in a b; do
    expect_eq "$s: orgs the old key opens" "$(accepted "$s" "$OLD")" 0
    expect_eq "$s: orgs the new key opens" "$(accepted "$s" "$NEW")" 1
  done
}
