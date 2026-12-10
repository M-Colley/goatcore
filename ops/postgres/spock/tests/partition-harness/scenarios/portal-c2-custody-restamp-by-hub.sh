# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Design §5.2 (schema version 10): within one assignment the hub's custody
# re-stamp overrides the owning site's enrolment. B owns slot idx 2, claimed
# and enrolled it before the cut. While cut off, the operator re-stamps its
# custody at the hub (A); B enrols it again; and a re-stamp is asked of B.
#
# Driven by: SQL, through the registry's own portal_restamp_slot (the custody
# PUT) and portal_enrol_slot (reg_restamp, reg_enrol in ../admin-stores.sh).
#
# Pass beyond the common conditions: the re-stamp at B is refused; after heal
# the hub's re-stamp is in force at both sites. Registry schema version 25: at
# A, B's enrolment arrives in an assignment A holds a re-stamp for and keeps A's
# record; at B, the hub's re-stamp row writes its values to the slot.

SB="c2c-b-$RUN"
EXPECT=""

seed() {
  reg_sites
  reg_hub_pool 4
  reg_ranges a:0-1 b:2-3
  sync_all
  reg_claim_idx b "$SB" > /dev/null
  reg_enrol b "$(reg_slot_at b 2)" owner-custodian-1 > /dev/null
  sync_all
}
write_a() { reg_restamp a "$(reg_slot_at a 2)" hub-custodian > "$SCRATCH/a"; }
write_b() {
  reg_enrol b "$(reg_slot_at b 2)" owner-custodian-2 > "$SCRATCH/b-enrol"
  reg_restamp b "$(reg_slot_at b 2)" site-b-custodian > "$SCRATCH/b-restamp"
}

check() {
  local s
  expect_eq "a: the hub re-stamps custody" "$(cat "$SCRATCH/a")" restamped
  expect_eq "b: a re-stamp asked of B" "$(sed 's/^refused:.*/refused/' "$SCRATCH/b-restamp")" refused
  for s in a b; do
    expect_eq "$s: custody of the slot" \
      "$(reg "$s" "SELECT coalesce(enrolled_by, '') FROM slots WHERE slot_id = '$(reg_slot_at "$s" 2)';")" hub-custodian
  done
}
