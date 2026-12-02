# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row P1. Class 4: unique by value.
# Pass beyond the common conditions (inventory §10, "One queue entry for the
# alias"): while cut off, each site claims a slot for the same alias (one
# handle, ADR 1039: one alias, one live slot); after heal the alias is one
# entry in the resolution queue at each site.
#
# Driven by: SQL in the shape of the registry's allocateSlot
# (ops/goat-zenoh-portal/internal/registry/slots.go), the claim behind
# POST /api/orgs (reg_claim in ../admin-stores.sh). The alias check is
# application-level inside the claim's transaction, so each site, cut off,
# sees no live slot for the alias and claims one. With the design's
# slot_ranges the two claims take two anchors, and the alias held twice is a
# class 4 value for the value_collisions view of design §3.1.

ALIAS="hl$(xid | cut -c1-8)"
EXPECT=""

seed() { reg_pool 4; }
write_a() { reg_claim a "$ALIAS" > "$SCRATCH/a"; }
write_b() { reg_claim b "$ALIAS" > "$SCRATCH/b"; }

check() {
  local s
  for s in a b; do
    expect_eq "$s: claim for $ALIAS while cut off" "$(grep -q '^refused' "$SCRATCH/$s" && cat "$SCRATCH/$s" || echo claimed)" claimed
    expect_eq "$s: queue entries for $ALIAS" "$(queue_entries "$s" portal_registry slots "$ALIAS")" 1
  done
}
