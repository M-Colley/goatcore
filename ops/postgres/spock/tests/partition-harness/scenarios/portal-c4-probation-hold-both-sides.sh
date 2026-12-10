# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row P31. Class 4: unique by value.
# Pass beyond the common conditions (inventory §10, "One queue entry"): while
# cut off, each site puts one entity on probation, and after heal both holds
# are in force at both sites and are one entry in the resolution queue at each
# site.
#
# Driven by: SQL in the shape of the registry's HoldProbation
# (ops/goat-zenoh-portal/internal/registry/probation.go), the write behind
# POST /api/access/probation: a "prob-" row with a random id. From schema
# version 9 the row records the site that made it (held_site), and one open
# hold is allowed per ref per site, so neither site refuses the other's hold;
# value_collisions lists the ref for the operator to close all but one. Each
# site names itself first (reg_sites), as a portal given GOAT_SITE does.

REF="ref-$(xid | cut -c1-12)"
EXPECT=""

seed() { reg_sites; }
hold() { # hold <site>
  reg "$1" "INSERT INTO probation (id, ref, reason, held_at, held_by, cure_by)
            VALUES ('prob-$(xid)', '$REF', 'held at $1', $(now_s), 'site_$1', $(( $(now_s) + 86400 )));"
}
write_a() { hold a; }
write_b() { hold b; }

check() {
  local s
  for s in a b; do
    expect_eq "$s: open holds for $REF" \
      "$(reg "$s" "SELECT string_agg(held_site, ',' ORDER BY held_site) FROM probation WHERE ref = '$REF' AND disposition = 'probation';")" \
      "site_a,site_b"
    expect_eq "$s: queue entries for $REF" "$(queue_entries "$s" portal_registry probation "$REF")" 1
  done
}
