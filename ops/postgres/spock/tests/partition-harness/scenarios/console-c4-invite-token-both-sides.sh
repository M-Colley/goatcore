# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row C2. Class 4: one invite token presented at both sites.
# Pass beyond the common conditions (inventory §10, "One queue entry for the
# token"): an invite minted at A; while cut off, its token is submitted at A
# and at B; B refuses it (409 not_owner, the invite is A's), and after heal
# the token has made one proposal, the same one at both sites.
#
# Driven by: the real console at each site (../admin-stores.sh):
# POST /api/onboard/invite at A before the cut, then the public intake
# POST /public/onboard/submit at each site (ConsumeInvite,
# ops/goat-id-console/internal/onboardstore/invites.go). The token stays in
# the scenario's scratch directory and is never printed.

EMAIL="c4-invite-$RUN@example.org"
EXPECT=""

seed() {
  con a POST /api/onboard/invite "{\"env\": \"$CONSOLE_ENV\"}" > "$SCRATCH/invite"
  jq -r .id "$SCRATCH/invite" > "$SCRATCH/id"
}
token() { jq -r .token "$SCRATCH/invite"; }
write_a() { con_submit a "$(token)" "$EMAIL" > "$SCRATCH/a"; }
write_b() { con_submit b "$(token)" "$EMAIL" > "$SCRATCH/b"; }

check() {
  local s id
  id="$(cat "$SCRATCH/id")"
  expect_eq "a: submit while cut off" "$(cat "$SCRATCH/a")" "201 -"
  expect_eq "b: submit while cut off" "$(cat "$SCRATCH/b")" "409 not_owner"
  for s in a b; do
    expect_eq "$s: proposals for the token's email" \
      "$(cdb "$s" "SELECT count(*) FROM onboard_proposals WHERE email = '$EMAIL';")" 1
    expect_eq "$s: the invite names that proposal" \
      "$(cdb "$s" "SELECT count(*) FROM onboard_invites i JOIN onboard_proposals p ON p.id = i.proposal_id
                   WHERE i.id = '$id' AND i.status = 'submitted';")" 1
  done
}
