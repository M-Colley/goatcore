# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row C19. Rule X10: a timer that acts on a lease.
# Pass beyond the common conditions (inventory §10, "Only the owner's reaper
# acts"): a proposal A owns, claimed by A's runner before the cut, whose claim
# has gone stale (the runner died); while cut off, each site's console runs
# its stale-claim sweep; A's puts the proposal back on the queue, B's leaves it
# alone, and after heal the proposal is approved at both sites with no
# conflict.
#
# Driven by: the real console at each site (../admin-stores.sh): intake,
# sponsor approval and approval at A, then POST /api/onboard/proposals/{id}/claim
# at A, before the cut. The claim is made stale with SQL that moves its
# claimed_at an hour back. The sweep is the console's own minute timer
# (RequeueStaleClaims, ops/goat-id-console/internal/onboardstore/proposals.go),
# which moves a claim older than ONBOARD_CLAIM_REQUEUE_AFTER (10 minutes by
# default) back to approved.

WHO="x10-reaper-$RUN"
EXPECT=""

status_at() { cdb "$1" "SELECT status FROM onboard_proposals WHERE id = '$(cat "$SCRATCH/id")';"; }

seed() {
  con_admit a "$WHO" "$WHO@example.org" > "$SCRATCH/id"
  con a POST "/api/onboard/proposals/$(cat "$SCRATCH/id")/claim" '{}' > /dev/null
  cdb a "UPDATE onboard_proposals SET claimed_at = claimed_at - 3600 WHERE id = '$(cat "$SCRATCH/id")';" > /dev/null
}
write_a() { # wait for A's sweep (it runs each minute)
  local i
  now_s > "$SCRATCH/cut"
  for i in $(seq 1 90); do
    [[ "$(status_at a)" == approved ]] && break
    sleep 1
  done
  status_at a > "$SCRATCH/a"
}
write_b() { # B's sweep has run at least once since the cut
  local left=$(( $(cat "$SCRATCH/cut") + 65 - $(now_s) ))
  if (( left > 0 )); then sleep "$left"; fi
  status_at b > "$SCRATCH/b"
}

check() {
  local s
  expect_eq "a: the proposal while cut off" "$(cat "$SCRATCH/a")" approved
  expect_eq "b: the proposal while cut off" "$(cat "$SCRATCH/b")" onboarding
  for s in a b; do
    expect_eq "$s: the proposal after heal" "$(status_at "$s")" approved
  done
}
