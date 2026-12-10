# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row P17. Class 2: changes to an owned record.
# Pass beyond the common conditions (inventory §10, "The non-owner edit is
# refused"): while cut off, each site sets the topic budget A granted and B
# also removes it; B's portal refuses both (409 not_owner_site, naming
# site_a), and after heal A's budget is the value at both sites.
#
# Driven through the portal's routes (reg_api): PUT and DELETE
# /api/budget-grants/{owner}, whose registry writes the store refuses at a site
# that does not own the budget (topic_budgets.owner_site, registry schema
# version 17).

OWNER="anchor-$(xid | cut -c1-12)"
EXPECT=""

seed() { reg_sites; reg_api a PUT "/api/budget-grants/$OWNER" '{"granted": 10, "note": "seeded"}' > "$SCRATCH/seed"; }
write_a() { reg_api a PUT "/api/budget-grants/$OWNER" '{"granted": 20, "note": "set at a"}' > "$SCRATCH/a"; }
write_b() {
  { reg_api b PUT "/api/budget-grants/$OWNER" '{"granted": 30, "note": "set at b"}'
    reg_api b DELETE "/api/budget-grants/$OWNER"; } | paste -sd' ' - > "$SCRATCH/b"
  cp "$SCRATCH/reg_api.message" "$SCRATCH/b.message"
}

check() {
  local s
  expect_eq "a: A's seed" "$(cat "$SCRATCH/seed")" "200 -"
  expect_eq "a: A's set" "$(cat "$SCRATCH/a")" "200 -"
  expect_eq "b: B's set and removal" "$(cat "$SCRATCH/b")" "409 not_owner_site 409 not_owner_site"
  expect_eq "b: the refusal names the owner" "$(grep -c 'site site_a' "$SCRATCH/b.message")" 1
  for s in a b; do
    expect_eq "$s: budget of $OWNER" "$(reg "$s" "SELECT granted FROM topic_budgets WHERE owner = '$OWNER';")" 20
    expect_eq "$s: owner of the budget" "$(reg "$s" "SELECT owner_site FROM topic_budgets WHERE owner = '$OWNER';")" site_a
  done
}
