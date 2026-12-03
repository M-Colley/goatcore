# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Rows C43, K6. Rule X6: a group removed from metadata_public.groups is a
# revocation (class 3): ledger kind kratos.identity.group, captured from the
# removal, with a guard that refuses a later write of the identity row that
# puts the group back without a reinstate (an extension of ADR 1193).
#
# Site B owns the identity (ADR 1205 D5), so B may edit its traits.
# Driven by: SQL at A, Kratos's admin API at B.
#   A, cut off: the console's PatchGroups (C43) or `goat members move` (K6)
#     removes HARNESS-X6-OLD. It is written as the row change Kratos's
#     `PATCH /admin/identities/{id}` makes to metadata_public, not through
#     Kratos, which also rewrites the credential rows (F-590).
#   B, cut off, a second later: the owner edits a trait through its Kratos
#     (`PATCH /admin/identities/{id}`), which saves the whole identity row,
#     metadata_public as B holds it included.
# Pass beyond the common conditions: HARNESS-X6-OLD absent at both sites after
# heal, the other group kept, B's edit kept.

EMAIL="k6-$RUN@harness.test"
EXPECT="
b kratos resolution identities update_update:keep_local 1
"

groups_of() { kr "$1" "SELECT coalesce(metadata_public->'groups', '[]'::jsonb) FROM identities WHERE id='$(cat "$SCRATCH/id")';"; }
seed() { kratos_create b "$EMAIL" "K6 person" '{"groups":["HARNESS-X6-OLD","HARNESS-X6-KEEP"]}' > "$SCRATCH/id"; }
write_a() {
  kr a "UPDATE identities
           SET metadata_public = jsonb_set(metadata_public, '{groups}', (metadata_public->'groups') - 'HARNESS-X6-OLD'),
               updated_at = now()
         WHERE id = '$(cat "$SCRATCH/id")';"
}
write_b() { sleep 1; kapi b PATCH "/admin/identities/$(cat "$SCRATCH/id")" '[{"op":"replace","path":"/traits/name","value":"K6 edited at B"}]' >/dev/null; }

check() {
  local id g; id=$(cat "$SCRATCH/id")
  for s in a b; do
    g=$(groups_of "$s")
    expect_eq "$s: removed group stays removed" "$(jq -r 'index("HARNESS-X6-OLD") // "absent"' <<<"$g")" absent
    expect_eq "$s: other group kept"            "$(jq -r 'index("HARNESS-X6-KEEP") != null' <<<"$g")" true
    expect_eq "$s: B's edit kept"               "$(kname "$s" "$id")" "K6 edited at B"
  done
}
