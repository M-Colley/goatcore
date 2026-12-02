# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Rows P3-P5. Class 2: changes to an owned record.
# Pass beyond the common conditions (inventory §10, "The non-owner edit is
# refused"): while cut off, each site edits the display name of an org A
# registered; B's edit changes nothing, and after heal A's name is the value at
# both sites.
#
# Driven by: SQL in the shape of the registry's UpdateVendorDisplayName
# (ops/goat-zenoh-portal/internal/registry/registry.go), the write behind
# PATCH /api/orgs/{vendor}; sponsorship (P4) and labels (P5) are the same row
# and the same filter. The design adds vendors.owner_site and the owner filter
# (reg_owned in ../admin-stores.sh).
#
# The scenario drives SQL in the store's shape with the design's filter: once
# a table has owner_site, B's write here changes nothing whether or not the
# portal's own handler filters. The portal's handler is not exercised; gate
# row I1 moves this scenario to the portal API.

V="h$(xid | cut -c1-9)"
EXPECT=""

seed() { reg_org a "$V"; }
edit() { # edit <site>
  reg_rows "$1" "UPDATE vendors SET display_name = 'edited at $1' WHERE prefix = '$V'$(reg_owned "$1" vendors) RETURNING 1"
}
write_a() { edit a > "$SCRATCH/a"; }
write_b() { edit b > "$SCRATCH/b"; }

check() {
  local s
  expect_eq "a: rows A's edit changed" "$(cat "$SCRATCH/a")" 1
  expect_eq "b: rows B's edit changed" "$(cat "$SCRATCH/b")" 0
  for s in a b; do
    expect_eq "$s: display name of $V" "$(reg "$s" "SELECT display_name FROM vendors WHERE prefix = '$V';")" "edited at a"
  done
}
