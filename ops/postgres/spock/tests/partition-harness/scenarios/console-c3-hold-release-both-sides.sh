# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row C17. Class 3: a release of a dormancy hold.
# Pass beyond the common conditions (inventory §10, "One release per hold;
# its outcome kept"): while cut off, an operator releases a hold at A and A's
# runner carries the release out; then an operator releases the same hold at
# B, which has not seen A's release. Both consoles accept it. After heal each
# site holds one release action for that hold, it reads as A's finished
# release with A's outcome at both sites, whichever site's copy of the action
# row last write wins kept, and B's runner has nothing to claim, so the release
# is not carried out a second time.
#
# Driven by: the real console at each site (../admin-stores.sh): the operator
# page POST /holds/{peer}/release through the trusted proxy, which checks the
# hold record and the live peer (the NetBird API stand-in) and queues the
# release through EnqueueHoldAction
# (ops/goat-id-console/internal/onboardstore/actions.go); A's runner's claim
# and result through the machine API, POST /api/onboard/actions/{id}/claim and
# /result, which records the outcome as its own row (outcomes.go). Before the
# cut the lifecycle sweep's record holds the peer, and NetBird lists it in the
# hold group only.

PEER="peer-$(xid | cut -c1-12)"
HOLD="$(( $(now_s) - 86400 ))"
# Both sites write the release under the one id derived from the hold
# (HoldActionID): the second insert of it is an insert_exists resolution at
# each site, and A's claim of it, arriving at B after B's later insert, an
# update_update there; B's later write is kept at both. A's outcome is a row
# only A wrote, so no resolution touches it.
EXPECT="a id_console_onboard resolution onboard_actions insert_exists:apply_remote 1
b id_console_onboard resolution onboard_actions insert_exists:keep_local 1
b id_console_onboard resolution onboard_actions update_update:keep_local 1"

seed() { hold_record "$PEER" "$HOLD"; live_peer "$PEER" All "$NB_HOLD_GROUP"; }
release() { # release <site>  -> the HTTP status of the release page's confirm
  op "$1" POST "/holds/$PEER/release" -o /dev/null -w '%{http_code}' \
    --data-urlencode "csrf=$(op_csrf "$1")" --data-urlencode "entered_at=$HOLD"
}
hold_actions() { # hold_actions <site> <select list> [condition]  -> over the hold's release actions, as the console reads them
  cdb "$1" "SELECT $2 FROM onboard_actions_effective WHERE kind = 'release_hold'
              AND params::jsonb->>'peer_id' = '$PEER'
              AND params::jsonb->>'hold_entered_at' = '$(jq -rn --argjson at "$HOLD" '$at | todate')' ${3:-};"
}
write_a() {
  local id token
  release a > "$SCRATCH/a"
  id="$(hold_actions a id)"; echo "$id" > "$SCRATCH/id"
  token="$(con a POST "/api/onboard/actions/$id/claim" '{}' | jq -r .claim_token)"
  con_status a POST "/api/onboard/actions/$id/result" \
    "{\"status\": \"done\", \"claim_token\": \"$token\", \"release\": {\"outcome\": \"released\", \"audit_outcome\": \"recorded\"}}" \
    > "$SCRATCH/a.result"
}
write_b() {
  release b > "$SCRATCH/b"
  hold_actions b "count(*) || ' ' || string_agg(status, ',')" > "$SCRATCH/b.rows"
}

check() {
  local s id; id="$(cat "$SCRATCH/id")"
  expect_eq "a: release while cut off" "$(cat "$SCRATCH/a")" 303
  expect_eq "a: the runner's result for the release" "$(cat "$SCRATCH/a.result")" "200 -"
  expect_eq "b: release while cut off" "$(cat "$SCRATCH/b")" 303
  expect_eq "b: release actions while cut off" "$(cat "$SCRATCH/b.rows")" "1 queued"
  for s in a b; do
    expect_eq "$s: release actions for $PEER's hold after heal" "$(hold_actions "$s" "count(*) || ' ' || string_agg(id || '=' || status, ',')")" "1 $id=done"
    expect_eq "$s: outcomes of the release after heal" \
      "$(cdb "$s" "SELECT coalesce(string_agg(site || '=' || status, ',' ORDER BY site), '') FROM onboard_action_outcomes WHERE action_id = '$id';")" "site_a=done"
  done
  expect_eq "b: B's runner claims the release after heal" "$(con_status b POST "/api/onboard/actions/$id/claim" '{}' | cut -d' ' -f1)" 409
}
