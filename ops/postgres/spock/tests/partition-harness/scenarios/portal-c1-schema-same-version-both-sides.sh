# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row P22. Class 1, one key taken twice with different content.
# Pass beyond the common conditions (inventory §10, "One row for the version at
# both sites; the replaced upload is in the resolution queue"): while cut off,
# A and B each upload version v2 of one topic's schema, with different bytes.
# topic_schemas.id is derived from (topic_id, version), so both rows take one
# id; on heal Spock keeps one by last write (B's, written last) and records the
# other in spock.resolutions as insert_exists. Both sites then hold B's bytes,
# and value_collisions at each site lists the version with the sha256 kept and
# the one replaced, so the operator can have A's bytes uploaded again as a new
# version.
#
# Driven by: the portal's own InsertSchema
# (ops/goat-zenoh-portal/internal/registry/schemas.go) as uploadSchema calls it,
# run at each site (reg_go schema-upload).

V="h$(xid | cut -c1-9)"
EXPECT="a portal_registry resolution topic_schemas insert_exists:apply_remote 1
b portal_registry resolution topic_schemas insert_exists:keep_local 1"

upload() { # upload <site> <version> <bytes>  -> the new row's id, or "refused: <reason>"
  reg_go "$1" schema-upload "$V" "$V/harness/schema/v1" "$2" "$3" "site_$1"
}
sha() { printf '%s' "$1" | sha256sum | cut -d' ' -f1; }
seed() {
  reg_org a "$V"
  reg_topic a "$V" "$V/harness/schema/v1" > /dev/null
  upload a v1 "schema v1" > /dev/null
}
write_a() { upload a v2 "schema v2 from a" > "$SCRATCH/a"; }
write_b() { upload b v2 "schema v2 from b" > "$SCRATCH/b"; }

check() {
  local s tid kept replaced
  tid=$(reg a "SELECT id FROM topics WHERE vendor_prefix = '$V';")
  kept=$(sha "schema v2 from b")
  replaced=$(sha "schema v2 from a")
  for s in a b; do
    expect_eq "$s: uploading v2 while cut off" "$(grep -q '^refused' "$SCRATCH/$s" && cat "$SCRATCH/$s" || echo accepted)" accepted
  done
  for s in a b; do
    expect_eq "$s: schema versions of $V's topic, with their bytes" \
      "$(reg "$s" "SELECT coalesce(string_agg(s.version || '=' || coalesce(convert_from(s.content, 'UTF8'), 'no bytes'), ',' ORDER BY s.version), '')
                     FROM topic_schemas s WHERE s.topic_id = $tid;")" \
      "v1=schema v1,v2=schema v2 from b"
    expect_eq "$s: resolution queue entries for v2 of $V's topic" \
      "$(reg "$s" "SELECT coalesce(string_agg(kind || ' ' || detail, ' | '), '') FROM value_collisions
                     WHERE table_name = 'topic_schemas' AND value = '$tid,v2';")" \
      "collision version v2 uploaded at two sites with different bytes: sha256 $kept kept, $replaced replaced; upload the replaced bytes as a new version"
  done
}
