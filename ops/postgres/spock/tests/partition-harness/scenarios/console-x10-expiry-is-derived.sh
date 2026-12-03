# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row C15. Rule X10: a read that stored a derived state.
# Pass beyond the common conditions (inventory §10, "No write at the non-owner
# site"): an invite minted at A whose expiry has passed; while cut off, each
# site's console reads it; both answer that it has expired, B's copy of the row
# is not written, and after heal the invite is expired at both sites with no
# conflict. (Row C22's close of a reactivation request on a read is an
# operator page, with no machine route; it is not driven here.)
#
# Driven by: the real console's machine API at each site (../admin-stores.sh):
# POST /api/onboard/invite at A, with SQL that moves its expires_at an hour
# back, before the cut; then GET /api/onboard/invites/{id} at each site, which
# reads the invite through lazyExpire
# (ops/goat-id-console/internal/onboardstore/invites.go).

EXPECT=""

stored() { cdb "$1" "SELECT status FROM onboard_invites WHERE id = '$(cat "$SCRATCH/id")';"; }
read_at() { # read_at <site>  -> the status the console answers, then the row's stored status at that site
  echo "$(con "$1" GET "/api/onboard/invites/$(cat "$SCRATCH/id")" | jq -r .status) $(stored "$1")"
}

seed() {
  con a POST /api/onboard/invite "{\"env\": \"$CONSOLE_ENV\"}" | jq -r .id > "$SCRATCH/id"
  cdb a "UPDATE onboard_invites SET expires_at = $(( $(now_s) - 3600 )) WHERE id = '$(cat "$SCRATCH/id")';" > /dev/null
}
write_a() { read_at a > "$SCRATCH/a"; }
write_b() { read_at b > "$SCRATCH/b"; }

check() {
  local s
  expect_eq "a: answered, then stored, while cut off" "$(cat "$SCRATCH/a")" "expired expired"
  expect_eq "b: answered, then stored, while cut off" "$(cat "$SCRATCH/b")" "expired invited"
  for s in a b; do
    expect_eq "$s: stored after heal" "$(stored "$s")" expired
  done
}
