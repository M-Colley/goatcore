# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row P22. Class 1: new rows with site-unique or derived ids.
# Pass beyond the common conditions (inventory §10, "Both versions present;
# schema bytes readable at both sites"): while cut off, A uploads version v2 and
# B version v3 of one topic's schema, and after heal both sites hold v1, v2 and
# v3, with the bytes of each in the store.
#
# Driven by: SQL in the shape of the registry's InsertSchema
# (ops/goat-zenoh-portal/internal/registry/schemas.go), the write behind
# POST /api/orgs/{vendor}/topics/{id}/schemas. Before the cut the org, the topic
# and v1 are registered at A. topic_schemas.id is a per-site identity column and
# the file is written under the uploading site's SchemaDir; the design keys the
# row on (topic_id, version) and keeps the bytes in the row (design §5 B4).

V="h$(xid | cut -c1-9)"
EXPECT=""

upload() { # upload <site> <version>  -> the new row's id, or "refused: <reason>"
  local out
  if out="$(reg "$1" "INSERT INTO topic_schemas (topic_id, version, file_path, size_bytes, sha256, uploaded_at, uploaded_by)
                      SELECT id, '$2', id || '/$2.fds', 4, 'not-a-digest', $(now_s), 'site_$1'
                        FROM topics WHERE vendor_prefix = '$V' AND key_pattern = '$V/harness/schema/v1'
                      RETURNING id;" 2>&1)"; then
    echo "$out"
  else
    echo "refused: $(grep -E 'ERROR|DETAIL' <<<"$out" | sed -E 's/^.*(ERROR|DETAIL): *//' | paste -sd ' ' -)"
  fi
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
    expect_eq "$s: schema versions of $V's topic" \
      "$(reg "$s" "SELECT coalesce(string_agg(s.version, ',' ORDER BY s.version), '')
                     FROM topic_schemas s JOIN topics t ON t.id = s.topic_id WHERE t.vendor_prefix = '$V';")" "v1,v2,v3"
    expect_eq "$s: a column of topic_schemas holding the schema bytes" \
      "$(reg "$s" "SELECT coalesce(string_agg(column_name, ','), 'none: each file is on the uploading site''s disk')
                     FROM information_schema.columns WHERE table_name = 'topic_schemas' AND data_type = 'bytea';")" content
  done
}
