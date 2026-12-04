# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Inventory rows P1, P14, P16. Class 2: changes to an owned record, refused at
# the site that does not own it (gate row I6; design
# island-mode-multi-writer.md §5.2, schema version 12). Slots idx 0-1 are in
# A's range and idx 2-3 in B's; A claimed idx 0 before the cut. While cut off,
# A sets the lifecycle class of its own slot, and B is asked to claim idx 1
# (A's range), to set the identity of A's slot and to set its lifecycle class.
#
# Driven by: SQL in the shape of the registry's AllocateSlot claim
# (ops/goat-zenoh-portal/internal/registry/slots.go), StampSlotIdentity and
# SetSlotLifecycleClass (registry/budgets.go), the writes behind POST
# /api/orgs, PUT /api/slots/{anchor}/identity and PUT
# /api/slots/{anchor}/lifecycle.
#
# Pass beyond the common conditions: each of B's three writes is refused at B,
# with the store's reason (the claim: the range; the others: the owner site);
# after heal idx 1 is free, A's slot has no identity, and its lifecycle class
# is A's at both sites.

SA="c2r-a-$RUN"
EXPECT=""

seed() {
  reg_sites
  reg_hub_pool 4
  reg_ranges a:0-1 b:2-3
  sync_all
  reg_claim_idx a "$SA" > "$SCRATCH/claim"
  sync_all
}
write_a() {
  reg_do a set "UPDATE slots SET lifecycle_class = 'test' WHERE slot_id = '$(reg_slot_at a 0)';" > "$SCRATCH/a"
}
write_b() {
  reg_do b claimed "UPDATE slots SET assigned_to = 'c2r-b-$RUN', assigned_at = $(now_s), revoked_at = NULL,
                           assignment_id = gen_random_uuid()::text, generation = generation + 1
                     WHERE slot_id = '$(reg_slot_at b 1)';" > "$SCRATCH/b-claim"
  reg_do b set "UPDATE slots SET identity_id = 'c2r-id-$RUN' WHERE slot_id = '$(reg_slot_at b 0)';" > "$SCRATCH/b-identity"
  reg_do b set "UPDATE slots SET lifecycle_class = 'real' WHERE slot_id = '$(reg_slot_at b 0)';" > "$SCRATCH/b-lifecycle"
}

c2r_refused_as() { # c2r_refused_as <file> <reason>  -> "refused" when the file records a refusal with that reason, else what it holds
  if grep -q "^refused:.* $2" "$1"; then echo refused; else cat "$1"; fi
}
check() {
  local s w
  expect_eq "a: A claimed idx" "$(cat "$SCRATCH/claim")" 0
  expect_eq "a: A sets its own slot's lifecycle class" "$(cat "$SCRATCH/a")" set
  expect_eq "b: B's claim of a slot in A's range" \
    "$(c2r_refused_as "$SCRATCH/b-claim" "is claimed only at the site whose range holds it")" refused
  for w in identity lifecycle; do
    expect_eq "b: B's $w change on A's slot" \
      "$(c2r_refused_as "$SCRATCH/b-$w" "is made only at the site that owns the slot")" refused
  done
  for s in a b; do
    expect_eq "$s: idx 1 is free" "$(reg "$s" "SELECT count(*) FROM slots WHERE slot_id = '$(reg_slot_at "$s" 1)' AND assigned_to IS NULL;")" 1
    expect_eq "$s: A's slot" \
      "$(reg "$s" "SELECT assigned_to || '/' || coalesce(identity_id, '') || '/' || lifecycle_class FROM slots WHERE slot_id = '$(reg_slot_at "$s" 0)';")" \
      "$SA//test"
  done
}
