# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Rows P25, P32. Class 2: changes to an owned record.
# Pass beyond the common conditions (inventory §10, "The non-owner decision is
# refused"): while cut off, B declines an access request and purges a probation
# hold that A filed, A approves and repairs them; B's decisions change nothing,
# and after heal A's decisions are the value at both sites.
#
# Driven by: SQL in the shape of the registry's DecideRequest
# (ops/goat-zenoh-portal/internal/registry/requests.go) and DecideProbation
# (probation.go): an UPDATE guarded on the pending state. The grant an approval
# mints (P25, its id derived from the request's in the design) is not made here.
# The design adds owner_site to both tables and the owner filter (reg_owned in
# ../admin-stores.sh).
#
# The scenario drives SQL in the store's shape with the design's filter: once
# a table has owner_site, B's write here changes nothing whether or not the
# portal's own handler filters. The portal's handler is not exercised; gate
# row I1 moves this scenario to the portal API.

REQ="dar-$(xid)"
HOLD="prob-$(xid)"
EXPECT=""

seed() {
  reg a "INSERT INTO data_access_requests (id, requester_id, producer, grantee_id, justification, created_at)
         VALUES ('$REQ', 'harness-requester', 'harness-producer', 'harness-requester', 'partition harness', $(now_s));"
  reg a "INSERT INTO probation (id, ref, reason, held_at, held_by, cure_by)
         VALUES ('$HOLD', 'ref-$HOLD', 'partition harness', $(now_s), 'partition-harness', $(( $(now_s) + 86400 )));"
}
decide() { # decide <site> <request status> <hold disposition>
  reg_rows "$1" "UPDATE data_access_requests SET status = '$2', decided_by = 'site_$1', decided_at = $(now_s)
                 WHERE id = '$REQ' AND status = 'pending'$(reg_owned "$1" data_access_requests) RETURNING 1"
  reg_rows "$1" "UPDATE probation SET disposition = '$3', decided_at = $(now_s), decided_by = 'site_$1'
                 WHERE id = '$HOLD' AND disposition = 'probation'$(reg_owned "$1" probation) RETURNING 1"
}
write_a() { decide a approved repaired | paste -sd' ' - > "$SCRATCH/a"; }
write_b() { decide b declined purged | paste -sd' ' - > "$SCRATCH/b"; }

check() {
  local s
  expect_eq "a: rows A's decisions changed (request, hold)" "$(cat "$SCRATCH/a")" "1 1"
  expect_eq "b: rows B's decisions changed (request, hold)" "$(cat "$SCRATCH/b")" "0 0"
  for s in a b; do
    expect_eq "$s: request $REQ" "$(reg "$s" "SELECT status FROM data_access_requests WHERE id = '$REQ';")" approved
    expect_eq "$s: hold $HOLD" "$(reg "$s" "SELECT disposition FROM probation WHERE id = '$HOLD';")" repaired
  done
}
