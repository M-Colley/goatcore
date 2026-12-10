# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row P24. Class 1: new rows with site-unique ids.
# Pass beyond the common conditions (inventory §10, "Two request rows"):
# while cut off, the same person asks for access to one producer at each
# site, and after heal both requests are at both sites.
#
# Driven by: SQL in the shape of the registry's CreateAccessRequest
# (ops/goat-zenoh-portal/internal/registry/requests.go): one
# data_access_requests row whose id is "dar-" and random hex.

WHO="$(xid)"
RA="dar-$(xid)"
RB="dar-$(xid)"
EXPECT=""

ask() { # ask <site> <id>
  reg "$1" "INSERT INTO data_access_requests (id, requester_id, producer, grantee_id, justification, created_at)
            VALUES ('$2', '$WHO', 'harness-producer', '$WHO', 'partition harness', $(now_s));"
}
write_a() { ask a "$RA"; }
write_b() { ask b "$RB"; }

check() {
  local s
  for s in a b; do
    expect_eq "$s: requests by $WHO" "$(reg "$s" "SELECT count(*) FROM data_access_requests WHERE requester_id = '$WHO';")" 2
  done
}
