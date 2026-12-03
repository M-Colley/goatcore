# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row C13. Class 2: changes to an owned record.
# Pass beyond the common conditions (inventory §10, "The non-owner edit is
# refused"): an invite minted at A; while cut off, an operator addresses it
# at A and at B; B's console does not write the row (B's copy keeps no
# address), and after heal both sites hold the address given at A.
#
# Driven by: the real console at each site (../admin-stores.sh), the invite
# minted with POST /api/onboard/invite at A before the cut, then the operator
# page POST /onboarding/invite/email/verify at each site through the trusted
# proxy (AddressInvite, ops/goat-id-console/internal/onboardstore/invites.go,
# owner-filtered with a site configured).

EXPECT=""

seed() {
  con a POST /api/onboard/invite "{\"env\": \"$CONSOLE_ENV\"}" | jq -r .id > "$SCRATCH/id"
}
address() { # address <site> <email>   the operator page's verify step for the seeded invite
  op "$1" POST /onboarding/invite/email/verify -o /dev/null -w '%{http_code}' \
    --data-urlencode "csrf=$(op_csrf "$1")" --data-urlencode "invite_id=$(cat "$SCRATCH/id")" \
    --data-urlencode "candidate_email=$2"
}
stored() { cdb "$1" "SELECT coalesce(candidate_email, '') FROM onboard_invites WHERE id = '$(cat "$SCRATCH/id")';"; }
write_a() { address a "c2-addr-a-$RUN@example.org" > "$SCRATCH/a"; stored a > "$SCRATCH/a.row"; }
write_b() { address b "c2-addr-b-$RUN@example.org" > "$SCRATCH/b"; stored b > "$SCRATCH/b.row"; }

check() {
  local s
  expect_eq "a: verify page answers" "$(cat "$SCRATCH/a")" 200
  expect_eq "b: verify page answers" "$(cat "$SCRATCH/b")" 200
  expect_eq "a: invite addressed at the owner site while cut off" "$(cat "$SCRATCH/a.row")" "c2-addr-a-$RUN@example.org"
  expect_eq "b: invite not addressed off the owner site" "$(cat "$SCRATCH/b.row")" ""
  for s in a b; do
    expect_eq "$s: invite owner" "$(cdb "$s" "SELECT owner_site FROM onboard_invites WHERE id = '$(cat "$SCRATCH/id")';")" site_a
    expect_eq "$s: invite address after heal" "$(stored "$s")" "c2-addr-a-$RUN@example.org"
  done
}
