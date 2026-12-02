# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row P2. Class 4: unique by value.
# Pass beyond the common conditions (inventory §10, "One queue entry"): while
# cut off, each site registers an org under one prefix on a goatnet without a
# slot pool, with different facts, and after heal the prefix is one entry in the
# resolution queue at each site.
#
# Driven by: SQL in the shape of the registry's CreateVendor
# (ops/goat-zenoh-portal/internal/registry/registry.go), the write behind
# POST /api/orgs, as reg_org in ../admin-stores.sh writes it. The prefix is the vendors
# primary key, so on heal Spock keeps one row by last write and records the
# other in spock.resolutions; the queue is the value_collisions view of design
# §3.1.

V="h$(xid | cut -c1-9)"
EXPECT="a portal_registry resolution vendors insert_exists:apply_remote 1
b portal_registry resolution vendors insert_exists:keep_local 1"

register() { # register <site>   CreateVendor then ApproveVendor, as reg_org, with the site's own display name
  reg "$1" "INSERT INTO vendors (prefix, api_key_hash, display_name, approved_at, approver, created_at)
            VALUES ('$V', 'not-a-hash', 'registered at $1', $(now_s), 'partition-harness', $(now_s));"
}
write_a() { register a; }
write_b() { sleep 1; register b; }

check() {
  local s
  for s in a b; do
    expect_eq "$s: queue entries for $V" "$(queue_entries "$s" portal_registry vendors "$V")" 1
  done
}
