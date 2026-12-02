# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row P17. Class 2: changes to an owned record.
# Pass beyond the common conditions (inventory §10, "The non-owner edit is
# refused"): while cut off, each site sets the topic budget A granted; B's edit
# changes nothing, and after heal A's budget is the value at both sites.
#
# Driven by: SQL in the shape of the registry's UpsertTopicBudget
# (ops/goat-zenoh-portal/internal/registry/budgets.go), the write behind
# PUT /api/budget-grants/{owner}: an upsert on the owner. The design adds
# topic_budgets.owner_site and the owner filter on the update arm (reg_owned in
# ../admin-stores.sh).
#
# The scenario drives SQL in the store's shape with the design's filter: once
# a table has owner_site, B's write here changes nothing whether or not the
# portal's own handler filters. The portal's handler is not exercised; gate
# row I1 moves this scenario to the portal API.

OWNER="anchor-$(xid | cut -c1-12)"
EXPECT=""

seed() {
  reg a "INSERT INTO topic_budgets (owner, granted, note, updated_at, updated_by)
         VALUES ('$OWNER', 10, 'seeded', $(now_s), 'partition-harness');"
}
grant() { # grant <site> <budget>
  reg_rows "$1" "INSERT INTO topic_budgets (owner, granted, note, updated_at, updated_by)
                 VALUES ('$OWNER', $2, 'set at $1', $(now_s), 'site_$1')
                 ON CONFLICT (owner) DO UPDATE SET granted = excluded.granted, note = excluded.note,
                   updated_at = excluded.updated_at, updated_by = excluded.updated_by
                 WHERE true$(reg_owned "$1" topic_budgets) RETURNING 1"
}
write_a() { grant a 20 > "$SCRATCH/a"; }
write_b() { grant b 30 > "$SCRATCH/b"; }

check() {
  local s
  expect_eq "a: rows A's edit changed" "$(cat "$SCRATCH/a")" 1
  expect_eq "b: rows B's edit changed" "$(cat "$SCRATCH/b")" 0
  for s in a b; do
    expect_eq "$s: budget of $OWNER" "$(reg "$s" "SELECT granted FROM topic_budgets WHERE owner = '$OWNER';")" 20
  done
}
