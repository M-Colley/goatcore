# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row C4. Class 2: changes to an owned record.
# Pass beyond the common conditions (inventory §10, "The non-owner transition
# is refused"): while cut off, B's console refuses a sponsor approval and a
# rejection of a proposal A owns, A's sponsor approval is accepted, and after
# heal both sites hold A's decision.
#
# Driven by: the real console's machine API at each site (../admin-stores.sh),
# POST /api/onboard/proposals/{id}/sponsor-approve and /reject. Before the cut,
# A's console files the proposal, so both sites hold it, owned by A. With a site
# configured the handler and the UPDATE refuse a site that does not own the row
# (inventory C4), answering 409 with the code not_owner.

WHO="c2-decide-$RUN"
EXPECT=""

seed() { con_intake a "$WHO" "$WHO@example.org" > "$SCRATCH/id"; }
write_a() {
  con_status a POST "/api/onboard/proposals/$(cat "$SCRATCH/id")/sponsor-approve" '{}' > "$SCRATCH/a.sponsor"
  cdb a "SELECT status FROM onboard_proposals WHERE id = '$(cat "$SCRATCH/id")';" > "$SCRATCH/a.status"
}
write_b() {
  local id; id="$(cat "$SCRATCH/id")"
  con_status b POST "/api/onboard/proposals/$id/sponsor-approve" '{}' > "$SCRATCH/b.sponsor"
  con_status b POST "/api/onboard/proposals/$id/reject" '{}' > "$SCRATCH/b.reject"
}

check() {
  local s id; id="$(cat "$SCRATCH/id")"
  expect_eq "a: sponsor approval at the owner site" "$(cat "$SCRATCH/a.sponsor")" "200 -"
  expect_eq "b: sponsor approval off the owner site" "$(cat "$SCRATCH/b.sponsor")" "409 not_owner"
  expect_eq "b: rejection off the owner site" "$(cat "$SCRATCH/b.reject")" "409 not_owner"
  expect_eq "a: owner of $WHO's proposal" "$(cdb a "SELECT owner_site FROM onboard_proposals WHERE id = '$id';")" site_a
  for s in a b; do
    expect_eq "$s: $WHO's proposal after heal" "$(cdb "$s" "SELECT status FROM onboard_proposals WHERE id = '$id';")" \
      "$(cat "$SCRATCH/a.status")"
  done
}
