# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Rows P1, P14-P16. Class 2: changes to an owned record.
# Pass beyond the common conditions (inventory §10, "Each claim is from its own
# site's range; no anchor assigned twice"): while cut off, each site claims a
# slot for a new person; after heal each person holds a different anchor at
# both sites, each anchor from its claiming site's range.
#
# Driven by: the portal's own claim rule. The sites record their names and
# site_a as hub (reg_sites), the hub writes the pool and the ranges site_a:0-1
# and site_b:2-3 (reg_hub_pool, reg_ranges, as InitializeSlotPool and
# ApplySlotRanges do), and each claim is AllocateSlot's statement: the first
# free slot portal_slot_claimable allows at that site (reg_claim_idx in
# ../admin-stores.sh). The HTTP handler is not exercised.

A_SYS="ha$(xid | cut -c1-8)"
B_SYS="hb$(xid | cut -c1-8)"
EXPECT=""

seed() {
  reg_sites
  reg_hub_pool 4
  reg_ranges a:0-1 b:2-3
}
claim() { # claim <site> <system>  -> the claimed idx, or "refused: no claimable slot"
  local idx
  idx="$(reg_claim_idx "$1" "$2")"
  echo "${idx:-refused: no claimable slot}"
}
write_a() { claim a "$A_SYS" > "$SCRATCH/a"; }
write_b() { claim b "$B_SYS" > "$SCRATCH/b"; }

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
  expect_eq "the two claims took one slot" "$(cmp -s "$SCRATCH/a" "$SCRATCH/b" && echo yes || echo no)" no
  for s in a b; do
    expect_eq "$s: the slot site $s claimed is in its own range" \
      "$(reg a "SELECT portal_slot_owner($(cat "$SCRATCH/$s"));")" "site_$s"
  done
}
