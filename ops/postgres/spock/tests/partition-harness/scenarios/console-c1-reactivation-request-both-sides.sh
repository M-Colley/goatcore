# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row C21. Class 1: new rows with derived ids.
# Pass beyond the common conditions (inventory §10, "One request row"): while
# cut off, the same peer asks at each site to be let out of one probation hold,
# and after heal both sites hold one request row for that hold.
#
# Driven by: SQL in the shape of the onboarding store's RequestReactivation
# (ops/goat-id-console/internal/onboardstore/probation.go), the write behind
# POST /__goat/probation/request: a "react-" row with a random id, owned by the
# site that took it, upserted on (peer_id, hold_entered_at).
#
# The design makes (peer_id, hold_entered_at) the key (inventory C21), so both
# sites write one row. Today the key is the random id and the pair is only a
# unique index.

PEER="peer-$(xid | cut -c1-12)"
HOLD="$(( $(now_s) - 3600 ))"
EXPECT=""

ask() { # ask <site>
  cdb "$1" "INSERT INTO probation_reactivation_requests
              (id, peer_id, peer_name, handle, hold_entered_at, requested_at, status, owner_site)
            VALUES ('react-$(xid | cut -c1-16)', '$PEER', 'harness-peer', 'harness', $HOLD, $(now_s), 'open', 'site_$1')
            ON CONFLICT (peer_id, hold_entered_at) DO UPDATE SET requested_at = excluded.requested_at;"
}
write_a() { ask a; }
write_b() { ask b; }

check() {
  local s
  for s in a b; do
    expect_eq "$s: requests for $PEER's hold" \
      "$(cdb "$s" "SELECT count(*) FROM probation_reactivation_requests WHERE peer_id = '$PEER' AND hold_entered_at = $HOLD;")" 1
  done
  expect_eq "the request for $PEER's hold at B" \
    "$(cdb b "SELECT coalesce(string_agg(id, ','), '') FROM probation_reactivation_requests WHERE peer_id = '$PEER';")" \
    "$(cdb a "SELECT coalesce(string_agg(id, ','), '') FROM probation_reactivation_requests WHERE peer_id = '$PEER';")"
}
