# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row C16. Rule X3: one pending action per proposal and kind.
# Pass beyond the common conditions (inventory §10): a person admitted and
# minted at A before the cut; while cut off, an operator asks for a handset
# key reissue at A and at B. A queues it; B refuses it, since A owns the
# proposal; after heal one reissue is pending at both sites, owned by A, so
# no second reissue reaches either runner.
#
# Driven by: the real console and the real onboard-runner at each site
# (../admin-stores.sh), the operator page POST /onboarding/{id}/handset-key/reissue
# at each site through the trusted proxy (EnqueueActionWithParams,
# ops/goat-id-console/internal/onboardstore/actions.go, which queues an action
# only at the proposal's owner site). The outcome is the redirect's flash.

WHO="x3-reissue-$RUN"
EXPECT=""

seed() {
  con_admit a "$WHO" "$WHO@example.org" > "$SCRATCH/id"
  runner_cycle a
}
reissue() { # reissue <site>  -> the flash the page redirects with
  op "$1" POST "/onboarding/$(cat "$SCRATCH/id")/handset-key/reissue" -o /dev/null -w '%{http_code} %{redirect_url}' \
    --data-urlencode "csrf=$(op_csrf "$1")" | tee "$SCRATCH/resp-$1" | sed -n 's/.*[?&]flash=\([^&]*\).*/\1/p'
}
write_a() { reissue a > "$SCRATCH/a"; }
write_b() { reissue b > "$SCRATCH/b"; }

check() {
  local s id
  for s in a b; do echo "      [$s] $(cat "$SCRATCH/resp-$s")"; done
  id="$(cat "$SCRATCH/id")"
  expect_eq "$WHO onboarded at A before the cut" "$(cdb a "SELECT status FROM onboard_proposals WHERE id = '$id';")" onboarded
  expect_eq "a: reissue at the owner site" "$(cat "$SCRATCH/a")" handset_queued
  expect_eq "b: reissue off the owner site" "$(cat "$SCRATCH/b")" handset_state
  for s in a b; do
    expect_eq "$s: pending handset reissues for $WHO" \
      "$(cdb "$s" "SELECT count(*) FROM onboard_actions WHERE proposal_id = '$id' AND kind = 'reissue_handset'
                   AND status IN ('queued', 'claimed', 'delivering');")" 1
    expect_eq "$s: owner of the reissue" \
      "$(cdb "$s" "SELECT string_agg(DISTINCT owner_site, ',') FROM onboard_actions WHERE proposal_id = '$id';")" site_a
  done
}
