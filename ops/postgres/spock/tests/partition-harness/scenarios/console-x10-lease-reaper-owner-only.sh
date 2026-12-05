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
# at A, before the cut. SQL then moves the claim's claimed_at back so that it
# goes stale STALE_IN seconds later, after the cut: a claim stale before the
# cut could be put back by A's sweep and replicated to B before the cut, and B
# would then show approved whatever its own sweep does. The sweep is the
# console's own minute timer (RequeueStaleClaims,
# ops/goat-id-console/internal/onboardstore/proposals.go), which moves a claim
# older than ONBOARD_CLAIM_REQUEUE_AFTER (10 minutes by default; the harness
# does not set it) back to approved and logs "stale claim re-queued" with the
# proposal's id. That log line says which site's sweep acted.
# Each sweep also logs "stale-claim requeue sweep pass", so B is read only
# after a sweep of its own on the stale copy.

CUT_ONLY='the sweep under test is a minute timer acting on a claim 10 minutes old, longer than any replication delay; with no cut, the requeue made at the owner reaches the other site within the delay'
WHO="x10-reaper-$RUN"
EXPECT=""

REQUEUE_AFTER=600 # ONBOARD_CLAIM_REQUEUE_AFTER's default
STALE_IN=90       # longer than seed's sync and the cut take

status_at() { cdb "$1" "SELECT status FROM onboard_proposals WHERE id = '$(cat "$SCRATCH/id")';"; }
# requeues_at <site>: the stale-claim requeues that site's console logged for the proposal.
requeues_at() {
  { docker logs "$PFX-console-$1" 2>&1 | grep -F '"stale claim re-queued"' \
      | grep -cF "\"proposal_id\":\"$(cat "$SCRATCH/id")\""; } || true
}

# sweeps_at <site>: the stale-claim sweep passes that site's console has logged.
sweeps_at() {
  { docker logs "$PFX-console-$1" 2>&1 | grep -cF '"stale-claim requeue sweep pass"'; } || true
}

seed() {
  local now
  con_admit a "$WHO" "$WHO@example.org" > "$SCRATCH/id"
  con a POST "/api/onboard/proposals/$(cat "$SCRATCH/id")/claim" '{}' > /dev/null
  now=$(now_s)
  echo $(( now + STALE_IN )) > "$SCRATCH/stale_at"
  cdb a "UPDATE onboard_proposals SET claimed_at = $(( now + STALE_IN - REQUEUE_AFTER )) WHERE id = '$(cat "$SCRATCH/id")';" > /dev/null
}
write_a() { # wait for A's sweep (it runs each minute) once the claim is stale
  local i stale_at
  stale_at=$(cat "$SCRATCH/stale_at")
  echo $(( stale_at - $(now_s) )) > "$SCRATCH/cut_margin"
  for i in $(seq 1 $(( stale_at + 90 - $(now_s) ))); do
    [[ "$(status_at a)" == approved ]] && break
    sleep 1
  done
  status_at a > "$SCRATCH/a"
}
write_b() { # B's sweep has run at least once since the claim went stale
  local i n0 left=$(( $(cat "$SCRATCH/stale_at") + 1 - $(now_s) ))
  if (( left > 0 )); then sleep "$left"; fi
  n0=$(sweeps_at b)
  for i in $(seq 1 75); do
    (( $(sweeps_at b) > n0 )) && break
    sleep 1
  done
  echo $(( $(sweeps_at b) - n0 )) > "$SCRATCH/b_sweeps"
  status_at b > "$SCRATCH/b"
}

check() {
  local s margin
  margin=$(cat "$SCRATCH/cut_margin")
  if (( margin > 0 )); then
    ok "the cut came ${margin}s before the claim went stale"
  else
    fail "harness: the cut came $(( -margin ))s after the claim went stale; raise STALE_IN"
  fi
  expect_eq "a: the proposal while cut off" "$(cat "$SCRATCH/a")" approved
  expect_eq "b: the proposal while cut off" "$(cat "$SCRATCH/b")" onboarding
  expect_eq "a: stale-claim requeues A's console logged" "$(requeues_at a)" 1
  if (( $(cat "$SCRATCH/b_sweeps") > 0 )); then
    ok "b: B's console swept after the claim went stale"
  else
    fail "b: B's console logged no stale-claim sweep within 75 s after the claim went stale"
  fi
  expect_eq "b: stale-claim requeues B's console logged" "$(requeues_at b)" 0
  for s in a b; do
    expect_eq "$s: the proposal after heal" "$(status_at "$s")" approved
  done
}
