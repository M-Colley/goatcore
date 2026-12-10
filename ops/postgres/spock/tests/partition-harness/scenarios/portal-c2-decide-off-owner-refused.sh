# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Rows P25, P32. Class 2: changes to an owned record.
# Pass beyond the common conditions (inventory §10, "The non-owner decision is
# refused"): while cut off, B declines an access request and purges a probation
# hold that A filed, A approves and repairs them; B's portal refuses both
# decisions (409 not_owner_site, naming site_a), and after heal A's decisions
# and the grant A's approval minted are the value at both sites.
#
# Driven through the portal's routes (reg_api): POST
# /api/access/requests/{id}/approve and /decline (the request's owner_site,
# schema version 5) and POST /api/access/probation/{id}/decide (the hold's
# owner_site, schema version 17).

REQ="dar-$(xid)"
HOLD="prob-$(xid)"
EXPECT=""

seed() {
  reg_sites
  reg a "INSERT INTO data_access_requests (id, requester_id, producer, grantee_id, justification, created_at)
         VALUES ('$REQ', 'harness-requester', 'harness-producer', 'harness-requester', 'partition harness', $(now_s));"
  reg a "INSERT INTO probation (id, ref, reason, held_at, held_by, cure_by)
         VALUES ('$HOLD', 'ref-$HOLD', 'partition harness', $(now_s), 'partition-harness', $(( $(now_s) + 86400 )));"
}
decide() { # decide <site> <approve|decline> <repaired|purged>  -> the two answers on one line
  { reg_api "$1" POST "/api/access/requests/$REQ/$2" '{"note": "partition harness"}'
    reg_api "$1" POST "/api/access/probation/$HOLD/decide" "{\"disposition\": \"$3\"}"; } | paste -sd' ' -
  cp "$SCRATCH/reg_api.message" "$SCRATCH/$1.message"
}
write_a() { decide a approve repaired > "$SCRATCH/a"; }
write_b() { decide b decline purged > "$SCRATCH/b"; }

check() {
  local s
  expect_eq "a: A's decisions (request, hold)" "$(cat "$SCRATCH/a")" "200 - 200 -"
  expect_eq "b: B's decisions (request, hold)" "$(cat "$SCRATCH/b")" "409 not_owner_site 409 not_owner_site"
  expect_eq "b: the refusal names the owner" "$(grep -c 'site site_a' "$SCRATCH/b.message")" 1
  for s in a b; do
    expect_eq "$s: request $REQ" "$(reg "$s" "SELECT status FROM data_access_requests_effective WHERE id = '$REQ';")" approved
    expect_eq "$s: grants minted for $REQ" "$(reg "$s" "SELECT count(*) FROM grants g JOIN data_access_decisions d ON d.grant_id = g.id WHERE d.request_id = '$REQ';")" 1
    expect_eq "$s: hold $HOLD" "$(reg "$s" "SELECT disposition FROM probation WHERE id = '$HOLD';")" repaired
  done
}
