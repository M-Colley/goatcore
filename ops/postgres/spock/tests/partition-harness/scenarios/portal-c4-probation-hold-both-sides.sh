# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row P31. Class 4: unique by value.
# Pass beyond the common conditions (inventory §10, "One queue entry"): while
# cut off, each site puts one entity on probation, and after heal the entity's
# two open holds are one entry in the resolution queue at each site.
#
# Driven by: SQL in the shape of the registry's HoldProbation
# (ops/goat-zenoh-portal/internal/registry/probation.go), the write behind
# POST /api/access/probation: a "prob-" row with a random id. Only one open hold
# per ref is allowed (the partial unique index probation_ref_open_idx), so each
# site refuses the other's hold on arrival; the queue is the value_collisions
# view of design §3.1.

REF="ref-$(xid | cut -c1-12)"
# The collision itself, at each site (the queue's input, design §3.1 class 4).
EXPECT="a portal_registry exception probation INSERT:unique 1
b portal_registry exception probation INSERT:unique 1"

hold() { # hold <site>
  reg "$1" "INSERT INTO probation (id, ref, reason, held_at, held_by, cure_by)
            VALUES ('prob-$(xid)', '$REF', 'held at $1', $(now_s), 'site_$1', $(( $(now_s) + 86400 )));"
}
write_a() { hold a; }
write_b() { hold b; }

check() {
  local s
  for s in a b; do
    expect_eq "$s: queue entries for $REF" "$(queue_entries "$s" portal_registry probation "$REF")" 1
  done
}
