# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Rows P18, P20. Rule X7: a record edited by its subject, not by a site.
# Pass beyond the common conditions (inventory §10, "The org's edit accepted at
# the non-creating site"): an org registered at A, with a topic and its default
# envelope, reaches B; while cut off the org, with its own key at B, edits its
# topic's description and sets its envelope; after heal both edits are the
# value at both sites.
#
# Driven by: SQL in the shape of the registry's UpdateTopic
# (ops/goat-zenoh-portal/internal/registry/registry.go) and UpsertEnvelope
# (envelope.go), the writes behind PATCH /api/orgs/{vendor}/topics/{id} and
# PUT /api/orgs/{vendor}/envelope. The portal's own handlers are not exercised,
# and no portal table has owner_site yet, so nothing here could refuse B's
# edit; I1 moves this scenario to the portal API, where a class 2 owner filter
# that ignored the subject would refuse it.

V="h$(xid | cut -c1-9)"
EXPECT=""

envelope() { # envelope <site> <source> <scale>   UpsertEnvelope's statement
  reg "$1" "INSERT INTO envelopes (anchor, min_msgs_per_s, mean_msgs_per_s, high_msgs_per_s, max_msgs_per_s,
                                   min_bytes_per_s, mean_bytes_per_s, high_bytes_per_s, max_bytes_per_s,
                                   source, class_key, created_at, updated_at)
            VALUES ('$V', $3, $3, $3, $3, $3, $3, $3, $3, '$2', 'harness', $(now_s), $(now_s))
            ON CONFLICT (anchor) DO UPDATE SET
              min_msgs_per_s = excluded.min_msgs_per_s, mean_msgs_per_s = excluded.mean_msgs_per_s,
              high_msgs_per_s = excluded.high_msgs_per_s, max_msgs_per_s = excluded.max_msgs_per_s,
              min_bytes_per_s = excluded.min_bytes_per_s, mean_bytes_per_s = excluded.mean_bytes_per_s,
              high_bytes_per_s = excluded.high_bytes_per_s, max_bytes_per_s = excluded.max_bytes_per_s,
              source = excluded.source, class_key = excluded.class_key, updated_at = excluded.updated_at;"
}

seed() {
  reg_org a "$V"
  reg_topic a "$V" "$V/telemetry/**" > /dev/null
  envelope a default 1
}
write_a() { :; }
write_b() {
  reg b "UPDATE topics SET description = 'edited by the org at b' WHERE vendor_prefix = '$V';"
  envelope b edited 7
}

check() {
  local s
  for s in a b; do
    expect_eq "$s: topic description" "$(reg "$s" "SELECT description FROM topics WHERE vendor_prefix = '$V';")" "edited by the org at b"
    expect_eq "$s: envelope source and max rate" "$(reg "$s" "SELECT source || ' ' || max_msgs_per_s FROM envelopes WHERE anchor = '$V';")" "edited 7"
  done
}
