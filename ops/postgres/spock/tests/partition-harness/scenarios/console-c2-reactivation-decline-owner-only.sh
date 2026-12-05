# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row C22, the decline. Class 2: a change to an owned record.
# Pass beyond the common conditions (inventory §10, "The non-owner decline is
# refused"): a reactivation request A took; while cut off, an operator declines
# it at A and at B; B's console refuses (409) and leaves its copy open, and
# after heal both sites hold A's decline.
#
# Driven by: the real console at each site (../admin-stores.sh), the operator
# page POST /reactivation-requests/{id}/decline through the trusted proxy
# (DeclineReactivationRequest, ops/goat-id-console/internal/onboardstore/probation.go,
# owner-filtered with a site configured). The request is seeded at A before the
# cut with SQL in the shape of RequestReactivation, as
# console-c1-reactivation-request-both-sides takes it: owned by site_a.

PEER="peer-$(xid | cut -c1-12)"
HOLD="$(( $(now_s) - 86400 ))"
EXPECT=""

stored() { cdb "$1" "SELECT status || ' ' || decision_reason FROM probation_reactivation_requests WHERE id = '$(cat "$SCRATCH/id")';"; }
decline() { # decline <site> <reason>  -> "<http status> <refusal>", the refusal "-" when the page says none
  local body code
  body="$(op "$1" POST "/reactivation-requests/$(cat "$SCRATCH/id")/decline" -w '\n%{http_code}' \
    --data-urlencode "csrf=$(op_csrf "$1")" --data-urlencode "reason=$2")"
  code="$(tail -1 <<<"$body")"
  if grep -q 'Another site owns this reactivation request' <<<"$body"; then echo "$code not_owner"; else echo "$code -"; fi
}

seed() {
  cdb a "INSERT INTO probation_reactivation_requests
           (id, peer_id, peer_name, handle, hold_entered_at, requested_at, status, owner_site)
         VALUES ('react-' || left(encode(sha256(convert_to('$PEER' || E'\\n' || $HOLD, 'UTF8')), 'hex'), 16),
                 '$PEER', 'host-$PEER', 'harness', $HOLD, $(now_s), 'open', 'site_a')
         RETURNING id;" > "$SCRATCH/id"
}
write_a() { decline a "c22-declined-at-a" > "$SCRATCH/a"; stored a > "$SCRATCH/a.row"; }
write_b() { decline b "c22-declined-at-b" > "$SCRATCH/b"; stored b > "$SCRATCH/b.row"; }

check() {
  local s
  expect_eq "a: decline at the owner site" "$(cat "$SCRATCH/a")" "303 -"
  expect_eq "b: decline off the owner site" "$(cat "$SCRATCH/b")" "409 not_owner"
  expect_eq "a: request while cut off" "$(cat "$SCRATCH/a.row")" "declined c22-declined-at-a"
  expect_eq "b: request while cut off" "$(cat "$SCRATCH/b.row")" "open "
  for s in a b; do
    expect_eq "$s: request owner" "$(cdb "$s" "SELECT owner_site FROM probation_reactivation_requests WHERE id = '$(cat "$SCRATCH/id")';")" site_a
    expect_eq "$s: request after heal" "$(stored "$s")" "declined c22-declined-at-a"
  done
}
