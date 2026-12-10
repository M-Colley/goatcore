# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row C22, the close. Rule X10: a read that stores a derived state.
# Pass beyond the common conditions (inventory §10, "No write at the non-owner
# site"): a reactivation request A took, for a hold that has since ended; while
# cut off, an operator opens the request queue at A and at B; A's read closes
# the request, B's read leaves its copy open, and after heal the request is
# closed at both sites with no conflict.
#
# Driven by: the real console at each site (../admin-stores.sh), the operator
# page GET /reactivation-requests through the trusted proxy, which closes a
# request whose hold has ended through CloseReactivationRequest
# (ops/goat-id-console/internal/onboardstore/probation.go, owner-filtered with a
# site configured). The hold has ended: the lifecycle sweep keeps no record of
# it and NetBird (the API stand-in) lists the peer back in its prior group. The
# request is seeded at A before the cut with SQL in the shape of
# RequestReactivation, owned by site_a.

PEER="peer-$(xid | cut -c1-12)"
HOLD="$(( $(now_s) - 86400 ))"
EXPECT=""

stored() { cdb "$1" "SELECT status FROM probation_reactivation_requests WHERE id = '$(cat "$SCRATCH/id")';"; }
read_at() { # read_at <site>  -> the queue page's HTTP status, then the row's stored status at that site
  echo "$(op "$1" GET /reactivation-requests -o /dev/null -w '%{http_code}') $(stored "$1")"
}

seed() {
  live_peer "$PEER" All "$NB_PRIOR_GROUP"
  cdb a "INSERT INTO probation_reactivation_requests
           (id, peer_id, peer_name, handle, hold_entered_at, requested_at, status, owner_site)
         VALUES ('react-' || left(encode(sha256(convert_to('$PEER' || E'\\n' || $HOLD, 'UTF8')), 'hex'), 16),
                 '$PEER', 'host-$PEER', 'harness', $HOLD, $(now_s), 'open', 'site_a')
         RETURNING id;" > "$SCRATCH/id"
}
write_a() { read_at a > "$SCRATCH/a"; }
write_b() { read_at b > "$SCRATCH/b"; }

check() {
  local s
  expect_eq "a: read, then stored, while cut off" "$(cat "$SCRATCH/a")" "200 closed"
  expect_eq "b: read, then stored, while cut off" "$(cat "$SCRATCH/b")" "200 open"
  for s in a b; do
    expect_eq "$s: stored after heal" "$(stored "$s")" closed
  done
}
