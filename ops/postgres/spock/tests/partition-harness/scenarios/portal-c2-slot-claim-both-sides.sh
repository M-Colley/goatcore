# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Rows P1, P14-P16. Class 2: changes to an owned record.
# Pass beyond the common conditions (inventory §10, "Each claim is from its own
# site's range; no anchor assigned twice"): while cut off, each site claims a
# slot for a new person; after heal each person holds a different anchor at
# both sites, each anchor from its claiming site's range.
#
# Driven by: SQL in the shape of the registry's allocateSlot
# (ops/goat-zenoh-portal/internal/registry/slots.go), the claim behind
# POST /api/orgs, POST /api/machines/enroll and the slot stamps P14-P16 that
# follow it (reg_claim in ../admin-stores.sh). The design adds
# slot_ranges(site, lo, hi) and the range filter on the claim (reg_ranged).
#
# The scenario drives SQL in the store's shape with the design's filter: once
# slot_ranges exists, each claim stays in its own range whether or not the
# portal's own handler filters. The portal's handler is not exercised; gate
# row I1 moves this scenario to the portal API.

A_SYS="ha$(xid | cut -c1-8)"
B_SYS="hb$(xid | cut -c1-8)"
EXPECT=""

seed() { reg_pool 4; }
write_a() { reg_claim a "$A_SYS" > "$SCRATCH/a"; }
write_b() { reg_claim b "$B_SYS" > "$SCRATCH/b"; }

check() {
  local s sys
  for s in a b; do
    expect_eq "$s: claim while cut off" "$(grep -q '^refused' "$SCRATCH/$s" && cat "$SCRATCH/$s" || echo claimed)" claimed
  done
  for s in a b; do
    for sys in "$A_SYS" "$B_SYS"; do
      expect_eq "$s: live slots held by $sys" \
        "$(reg "$s" "SELECT count(*) FROM slots WHERE assigned_to = '$sys' AND revoked_at IS NULL;")" 1
    done
  done
  expect_eq "the two claims took one anchor" "$(cmp -s "$SCRATCH/a" "$SCRATCH/b" && echo yes || echo no)" no
  if [[ "$(reg a "SELECT to_regclass('slot_ranges') IS NOT NULL;")" == t ]]; then
    for s in a b; do
      expect_eq "$s: site $s's anchor is in its own range" \
        "$(reg a "SELECT count(*) FROM slots WHERE slot_id = '$(cat "$SCRATCH/$s")'$(reg_ranged "$s");")" 1
    done
  fi
}
