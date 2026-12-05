# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Design §5.3 (slot_leaves, class 1; superseded_at, class 2), inventory P43,
# P44. A owns slots idx 0-1 and B idx 2-3; A has claimed idx 0. While cut off,
# A mints a leaf for idx 0 (valid a year) and frees the slot, which keeps it
# out of A's free pool until the leaf expires; the hub (A) moves the range
# 0-1 to B. After heal B claims a slot.
#
# Driven by: the portal's own code at each site (harness-schema claim, leaf,
# revoke: AllocateSlot, RecordSlotLeaf, RevokeSlot), and the hub's range move
# as `goat-zenoh-portal slot-range-remove` then ApplySlotRanges write it.
#
# Pass beyond the common conditions: both sites hold the leaf row, and B's
# claim takes idx 1, not the quarantined idx 0: slot_leaves replicates from
# registry version 19, so B holds A's leaf and its free pool skips idx 0. A's
# revoke supersedes the leaf in the same transaction (P44, superseded_at, set
# once from NULL at the slot's owner), and both sites hold the same time.

SA="c1lq-a-$RUN"; SB="c1lq-b-$RUN"
EXPECT=""

seed() {
  reg_sites
  reg_hub_pool 4
  reg_ranges a:0-1 b:2-3
  sync_all
  reg_portal a claim "$SA" > "$SCRATCH/claim-a"
  sync_all
}
write_a() {
  reg_portal a leaf "$(reg_slot_at a 0)" 365 > /dev/null
  reg_portal a revoke "$(reg_slot_at a 0)" > /dev/null
}
write_b() {
  # The hub's range move: remove A's range, then write it as B's.
  reg a "SELECT portal_remove_slot_range('site_a', 0, 1);
         INSERT INTO slot_ranges (site, lo, hi) VALUES ('site_b', 0, 1);" > /dev/null
}

check() {
  local s
  expect_eq "a: A claimed idx 0 before the cut" "$(cat "$SCRATCH/claim-a")" 0
  for s in a b; do
    expect_eq "$s: the leaf A minted for idx 0" \
      "$(reg "$s" "SELECT count(*) FROM slot_leaves WHERE slot_id = '$(reg_slot_at "$s" 0)' AND serial <> '';")" 1
  done
  expect_eq "a: A's revoke superseded its leaf" \
    "$(reg a "SELECT count(*) FROM slot_leaves WHERE slot_id = '$(reg_slot_at a 0)' AND serial <> '' AND superseded_at IS NOT NULL;")" 1
  expect_eq "b: the leaf's superseded_at, as at A" \
    "$(reg b "SELECT superseded_at FROM slot_leaves WHERE slot_id = '$(reg_slot_at b 0)' AND serial <> '';")" \
    "$(reg a "SELECT superseded_at FROM slot_leaves WHERE slot_id = '$(reg_slot_at a 0)' AND serial <> '';")"
  expect_eq "b: B's claim skips the quarantined slot" "$(reg_portal b claim "$SB" 2>&1)" 1
}
