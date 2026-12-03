# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Design §5.2 (schema version 10): a slot's enrolment record is written only by
# the owning site's enrolment. Slot idx 2 is in B's range and B claimed it
# before the cut. While cut off, the hub (A) is asked to enrol a machine on it,
# and B, its owner, enrols one.
#
# Driven by: SQL, through the registry's own portal_enrol_slot, the write
# behind RecordMachineEnrollment (reg_enrol in ../admin-stores.sh).
#
# Pass beyond the common conditions: the enrolment at A is refused; after heal
# B's record stands at both sites.

SB="c2e-b-$RUN"
EXPECT=""

seed() {
  reg_sites
  reg_hub_pool 4
  reg_ranges a:0-1 b:2-3
  sync_all
  reg_claim_idx b "$SB" > "$SCRATCH/claim"
  sync_all
}
write_a() { reg_enrol a "$(reg_slot_at a 2)" hub-custodian > "$SCRATCH/a"; }
write_b() { reg_enrol b "$(reg_slot_at b 2)" owner-custodian > "$SCRATCH/b"; }

check() {
  local s
  expect_eq "b: B claimed idx" "$(cat "$SCRATCH/claim")" 2
  expect_eq "a: the hub enrols a machine on B's slot" "$(sed 's/^refused:.*/refused/' "$SCRATCH/a")" refused
  expect_eq "b: B enrols a machine on its own slot" "$(cat "$SCRATCH/b")" enrolled
  for s in a b; do
    expect_eq "$s: the slot's enrolment record" \
      "$(reg "$s" "SELECT coalesce(enrolled_by, '') || '/' || coalesce(node_class, '') FROM slots WHERE slot_id = '$(reg_slot_at "$s" 2)';")" \
      "owner-custodian/SENSOR"
  done
}
