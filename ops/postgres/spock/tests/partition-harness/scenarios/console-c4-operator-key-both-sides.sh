# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row C26. Class 4: unique by value (one live operator key per person and goatnet).
# Pass beyond the common conditions (inventory §10, "One queue entry"): while
# cut off, each site's console takes a request for the same person on the same
# goatnet, and after heal the pair is one entry in the resolution queue at each
# site.
#
# Driven by: the real console's machine API at each site (../admin-stores.sh),
# POST /api/onboard/operator-keys with the runner's principal. Before the cut,
# A admits the person, so both sites hold the roster handle. operator_keys holds
# a random id; with a site the store has no unique index on (handle, env), and
# RequestOperatorKey checks for a live key under a lock on the pair, so each
# site takes its request, both rows replicate, and the pair is one entry of the
# value_collisions view of design §3.1. Only one of the two can be approved.

WHO="c26-opkey-$RUN"
EXPECT=""

seed() { con_admit a "$WHO" "$WHO@example.org" > /dev/null; }
write_a() { con_opkey_request a "$WHO" | awk '{print $1, $2}' > "$SCRATCH/a"; }
write_b() { con_opkey_request b "$WHO" | awk '{print $1, $2}' > "$SCRATCH/b"; }

check() {
  local s
  expect_eq "a: request taken while cut off" "$(cat "$SCRATCH/a")" "200 -"
  expect_eq "b: request taken while cut off" "$(cat "$SCRATCH/b")" "200 -"
  for s in a b; do
    expect_eq "$s: queue entries for $WHO's key" "$(queue_entries "$s" id_console_onboard operator_keys "$WHO")" 1
    expect_eq "$s: requests for $WHO" \
      "$(cdb "$s" "SELECT count(*) FROM operator_keys WHERE handle = '$WHO' AND env = '$CONSOLE_ENV';")" 2
  done
}
