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
# claimed_at an hour back. The sweep is the console's own timer
# (RequeueStaleClaims, ops/goat-id-console/internal/onboardstore/proposals.go),
# which moves a claim older than ONBOARD_CLAIM_REQUEUE_AFTER (10 minutes by
# default) back to approved. It runs every ONBOARD_CLAIM_SWEEP_EVERY, a minute
# by default; the harness sets CONSOLE_CLAIM_SWEEP_SECONDS (../admin-stores.sh)
# so that both sites' sweeps run inside the delay run's window. A's claim is
# made and goes stale twice, and each time A's sweep re-queues it: two sweeps
# a few seconds apart, which a sweep that runs each minute cannot give. The
# first stale claim reaches B before the window opens, with A's console paused
# (docker pause) so that A's sweep cannot act on it before then; the second is
# made and goes stale at A inside the window. Each console logs "stale claim
# re-queued" with the proposal's id, which says which site's sweep acted.

WHO="x10-reaper-$RUN"
EXPECT=""

status_at() { cdb "$1" "SELECT status FROM onboard_proposals WHERE id = '$(cat "$SCRATCH/id")';"; }
# requeues_at <site>: the stale-claim requeues that site's console logged for the proposal.
requeues_at() {
  { docker logs "$PFX-console-$1" 2>&1 | grep -F '"stale claim re-queued"' \
      | grep -cF "\"proposal_id\":\"$(cat "$SCRATCH/id")\""; } || true
}

claim() { # A's runner claims the proposal
  con a POST "/api/onboard/proposals/$(cat "$SCRATCH/id")/claim" '{}' > /dev/null
}
go_stale() { # A's runner died an hour ago
  cdb a "UPDATE onboard_proposals SET claimed_at = claimed_at - 3600 WHERE id = '$(cat "$SCRATCH/id")';" > /dev/null
}
requeued_at_a() { # wait for A's sweep to put the proposal back on the queue
  local i
  for i in $(seq 1 $(( 3 * CONSOLE_CLAIM_SWEEP_SECONDS + 2 ))); do
    [[ "$(status_at a)" == approved ]] && break
    sleep 1
  done
  status_at a
}

seed() { # stale at both sites (run.sh syncs after seed); A's console is paused until the window
  con_admit a "$WHO" "$WHO@example.org" > "$SCRATCH/id"
  claim
  docker pause "$PFX-console-a" > /dev/null
  go_stale
}
write_a() { # A's sweep re-queues the stale claim, then a second one
  now_s > "$SCRATCH/cut"
  docker unpause "$PFX-console-a" > /dev/null
  requeued_at_a > "$SCRATCH/a1"
  if [[ "$(cat "$SCRATCH/a1")" != approved ]]; then cp "$SCRATCH/a1" "$SCRATCH/a"; return 0; fi
  claim
  go_stale
  requeued_at_a > "$SCRATCH/a"
}
write_b() { # B's sweep has run at least twice since the cut
  local left=$(( $(cat "$SCRATCH/cut") + 2 * CONSOLE_CLAIM_SWEEP_SECONDS + 1 - $(now_s) ))
  if (( left > 0 )); then sleep "$left"; fi
  status_at b > "$SCRATCH/b"
}

check() {
  local s
  expect_eq "a: the proposal after A's first sweep" "$(cat "$SCRATCH/a1")" approved
  expect_eq "a: the proposal after A's second sweep" "$(cat "$SCRATCH/a")" approved
  expect_eq "b: the proposal while cut off" "$(cat "$SCRATCH/b")" onboarding
  expect_eq "a: stale-claim requeues A's console logged" "$(requeues_at a)" 2
  expect_eq "b: stale-claim requeues B's console logged" "$(requeues_at b)" 0
  for s in a b; do
    expect_eq "$s: the proposal after heal" "$(status_at "$s")" approved
  done
}
