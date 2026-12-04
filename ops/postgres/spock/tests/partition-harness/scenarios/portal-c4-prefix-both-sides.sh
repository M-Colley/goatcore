# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row P2. Class 4: unique by value.
# Pass beyond the common conditions (inventory §10, "One queue entry"): while
# cut off, each site registers an org under one prefix on a goatnet without a
# slot pool, with different facts, and after heal the prefix is one entry in the
# resolution queue at each site.
#
# Driven by: SQL in the shape of the registry's CreateVendor
# (ops/goat-zenoh-portal/internal/registry/registry.go), the write behind
# POST /api/orgs, as reg_org in ../admin-stores.sh writes it (the org row holds
# no API key from schema version 5). The vendors key is a random id and the
# prefix is a secondary unique index, so on heal each site refuses the other's
# row (23505 on vendors_prefix_key, logged in spock.exception_log) and keeps its
# own: the sites hold different rows until the prefix is the key (design §3.1,
# class 4: each secondary unique index becomes the primary key or is removed).

V="h$(xid | cut -c1-9)"
EXPECT="a portal_registry exception vendors INSERT:unique 1
b portal_registry exception vendors INSERT:unique 1"

register() { # register <site>   CreateVendor then ApproveVendor, as reg_org, with the site's own display name
  reg "$1" "INSERT INTO vendors (prefix, display_name, approved_at, approver, created_at)
            VALUES ('$V', 'registered at $1', $(now_s), 'partition-harness', $(now_s));"
}
write_a() { register a; }
write_b() { sleep 1; register b; }

check() {
  local s
  for s in a b; do
    expect_eq "$s: queue entries for $V" "$(queue_entries "$s" portal_registry vendors "$V")" 1
  done
}
