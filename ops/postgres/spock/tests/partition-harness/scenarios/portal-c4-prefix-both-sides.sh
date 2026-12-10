# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row P2. Class 4: unique by value.
# Pass beyond the common conditions (inventory §10, "One queue entry"): while
# cut off, each site registers an org under one prefix on a goatnet without a
# slot pool, with different facts, and after heal the prefix is one entry in the
# resolution queue at each site.
#
# Driven by: SQL in the shape of the registry's CreateVendor
# (ops/goat-zenoh-portal/internal/registry/registry.go), the write behind
# POST /api/orgs, as reg_org in ../admin-stores.sh writes it. The vendors key is
# a uuid made at the creating site. The prefix is not an index (design §3.1,
# class 4: each secondary unique index becomes the primary key or is removed):
# a site still refuses a second org under a prefix it holds, and Spock's apply
# takes the other site's org, so after heal both sites hold both org rows and
# the prefix is one entry of the value_collisions view.

V="h$(xid | cut -c1-9)"
EXPECT=""

register() { # register <site> <name>   CreateVendor then ApproveVendor, as reg_org, with the given display name
  reg "$1" "INSERT INTO vendors (prefix, display_name, approved_at, approver, created_at)
            VALUES ('$V', '$2', $(now_s), 'partition-harness', $(now_s));" 2>&1
}
write_a() {
  register a "registered at a" > /dev/null
  register a "registered twice at a" > "$SCRATCH/a-again" || true
}
write_b() { sleep 1; register b "registered at b" > /dev/null; }

check() {
  local s
  expect_eq "a: a second org under a prefix the site holds is refused" \
    "$(grep -c 'duplicate key value' "$SCRATCH/a-again")" 1
  for s in a b; do
    expect_eq "$s: orgs under $V" "$(reg "$s" "SELECT count(*) FROM vendors WHERE prefix = '$V';")" 2
    expect_eq "$s: queue entries for $V" "$(queue_entries "$s" portal_registry vendors "$V")" 1
  done
}
