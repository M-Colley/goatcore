# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row P22. Class 1: new rows with site-unique or derived ids.
# Pass beyond the common conditions (inventory §10, "Both versions present;
# schema bytes readable at both sites"): while cut off, A uploads version v2 and
# B version v3 of one topic's schema, and after heal both sites hold v1, v2 and
# v3, with the bytes of each in the row.
#
# Driven by: the portal's own InsertSchema
# (ops/goat-zenoh-portal/internal/registry/schemas.go) as uploadSchema calls it,
# the write behind POST /api/orgs/{vendor}/topics/{id}/schemas, run at each
# site (reg_go schema-upload). Before the cut the org, the topic and v1 are
# registered at A. topic_schemas.id is derived from (topic_id, version)
# (schema version 5) and the bytes are in the row's content column (schema
# version 21, design §5 B4), so the site that did not upload a version can
# serve it.

V="h$(xid | cut -c1-9)"
EXPECT=""

upload() { # upload <site> <version>  -> the new row's id, or "refused: <reason>"
  reg_go "$1" schema-upload "$V" "$V/harness/schema/v1" "$2" "schema $2" "site_$1"
}
seed() {
  reg_org a "$V"
  reg_topic a "$V" "$V/harness/schema/v1" > /dev/null
  upload a v1 > /dev/null
}
write_a() { upload a v2 > "$SCRATCH/a"; }
write_b() { upload b v3 > "$SCRATCH/b"; }

check() {
  local s
  for s in a b; do
    expect_eq "$s: uploading a version while cut off" "$(grep -q '^refused' "$SCRATCH/$s" && cat "$SCRATCH/$s" || echo accepted)" accepted
  done
  for s in a b; do
    expect_eq "$s: schema versions of $V's topic, with their bytes" \
      "$(reg "$s" "SELECT coalesce(string_agg(s.version || '=' || coalesce(convert_from(s.content, 'UTF8'), 'no bytes'), ',' ORDER BY s.version), '')
                     FROM topic_schemas s JOIN topics t ON t.id = s.topic_id WHERE t.vendor_prefix = '$V';")" \
      "v1=schema v1,v2=schema v2,v3=schema v3"
  done
}
