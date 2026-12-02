# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Rows C1, C3. Class 4: unique by value.
# Pass beyond the common conditions (inventory §10, "One queue entry for the
# email"): while cut off, each site's console takes an intake for one email, and
# after heal the two live proposals for that email are one entry in the
# resolution queue at each site.
#
# Driven by: the real console's machine API at each site (../admin-stores.sh),
# POST /api/onboard/intake. Nothing in the store makes an email unique, so both
# sites accept it; the queue is the value_collisions view of design §3.1.

WHO="c4-email-$RUN"
EMAIL="$WHO@example.org"
EXPECT=""

write_a() { con_intake a "$WHO-a" "$EMAIL" > "$SCRATCH/a"; }
write_b() { con_intake b "$WHO-b" "$EMAIL" > "$SCRATCH/b"; }

check() {
  local s
  for s in a b; do
    expect_eq "$s: proposals for $EMAIL" \
      "$(cdb "$s" "SELECT count(*) FROM onboard_proposals WHERE lower(email) = lower('$EMAIL');")" 2
    expect_eq "$s: queue entries for $EMAIL" "$(queue_entries "$s" id_console_onboard onboard_proposals "$EMAIL")" 1
  done
}
