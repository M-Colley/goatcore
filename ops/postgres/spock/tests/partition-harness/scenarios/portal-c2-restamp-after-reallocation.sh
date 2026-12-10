# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Design §5.2 (schema version 10): a newer assignment always wins. B owns slot
# idx 2, claimed and enrolled it before the cut. While cut off, B revokes it
# and allocates it to another system, which it enrols; the operator, who has
# not seen that, re-stamps the old assignment's custody at the hub (A).
#
# Driven by: SQL: reg_reallocate (RevokeSlot, then AllocateSlot), reg_enrol
# and reg_restamp in ../admin-stores.sh. The hub's re-stamp is made second (in
# write_b, at A), so it is the later write.
#
# Pass beyond the common conditions: after heal the slot holds the new system
# and its enrolment at both sites; the re-stamp of the old assignment was not
# applied. Registry schema version 25: at B, the hub's re-stamp of the old
# assignment queues the slot, and B's directives tick after heal writes it
# again, so its row reaches A later than the hub's re-stamp.

SB="c2r-b-$RUN"; SB2="c2r-b2-$RUN"
# At A, B's three writes in the cut (the revoke and the allocation of the
# re-allocation, then the enrolment) each lose to the hub's later re-stamp;
# B's re-assert after heal is what carries the new assignment to A.
EXPECT="a portal_registry resolution slots update_update:keep_local 3"

seed() {
  reg_sites
  reg_hub_pool 4
  reg_ranges a:0-1 b:2-3
  sync_all
  reg_claim_idx b "$SB" > /dev/null
  reg_enrol b "$(reg_slot_at b 2)" owner-custodian-1 > /dev/null
  sync_all
}
write_a() {
  reg_reallocate b "$(reg_slot_at b 2)" "$SB2"
  reg_enrol b "$(reg_slot_at b 2)" owner-custodian-new > "$SCRATCH/b"
}
write_b() { reg_restamp a "$(reg_slot_at a 2)" hub-custodian > "$SCRATCH/a"; }

check() {
  local s
  expect_eq "b: B enrols the new system" "$(cat "$SCRATCH/b")" enrolled
  for s in a b; do
    expect_eq "$s: the slot's system and custody" \
      "$(reg "$s" "SELECT coalesce(assigned_to, '') || '/' || coalesce(enrolled_by, '') FROM slots WHERE slot_id = '$(reg_slot_at "$s" 2)';")" \
      "$SB2/owner-custodian-new"
  done
}
