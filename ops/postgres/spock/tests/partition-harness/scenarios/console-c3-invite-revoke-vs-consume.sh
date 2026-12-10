# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row C14. Class 3: a revocation (design §3.1, ledger kind console.invite).
# Pass beyond the common conditions (inventory §10, "Token refused at both
# sites after heal"): an invite minted at A; while cut off, its token is
# submitted at A and B revokes the invite; after heal the invite is revoked
# at both sites, each site's ledger holds the revocation, and the token is
# refused at both sites.
#
# Driven by: the real console at each site (../admin-stores.sh):
# POST /api/onboard/invite at A before the cut, the public intake
# POST /public/onboard/submit at A (ConsumeInvite) and
# POST /api/onboard/invites/{id}/revoke at B (RevokeInvite,
# ops/goat-id-console/internal/onboardstore/invites.go), which write the same
# onboard_invites row. The token stays in the scenario's scratch directory and
# is never printed.

EMAIL="c3-invite-$RUN@example.org"
# Both sites update one row; B's, the later, is kept by last write.
EXPECT="b id_console_onboard resolution onboard_invites update_update:keep_local 1"

seed() {
  con a POST /api/onboard/invite "{\"env\": \"$CONSOLE_ENV\"}" > "$SCRATCH/invite"
  jq -r .id "$SCRATCH/invite" > "$SCRATCH/id"
}
token() { jq -r .token "$SCRATCH/invite"; }
write_a() { con_submit a "$(token)" "$EMAIL" > "$SCRATCH/a"; }
write_b() { sleep 1; con_status b POST "/api/onboard/invites/$(cat "$SCRATCH/id")/revoke" '{}' > "$SCRATCH/b"; }

check() {
  local s id
  id="$(cat "$SCRATCH/id")"
  expect_eq "a: submit while cut off" "$(cat "$SCRATCH/a")" "201 -"
  expect_eq "b: revoke while cut off" "$(cat "$SCRATCH/b")" "200 -"
  # The status every reader sees: the console reads invites through
  # onboard_invites_effective, which is revoked while the ledger holds a revoke
  # (ledger.go). The table's own status column is the last write's, and which
  # write is last depends on the sites' clocks; the revocation does not.
  for s in a b; do
    expect_eq "$s: status of the invite" "$(cdb "$s" "SELECT status FROM onboard_invites_effective WHERE id = '$id';")" revoked
    expect_eq "$s: ledger rows for the invite" "$(con_ledger "$s" console.invite "$id")" 1
    expect_eq "$s: the token after heal" "$(con_submit "$s" "$(token)" "again-$EMAIL")" "409 used_link"
  done
}
