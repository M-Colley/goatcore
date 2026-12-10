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
#   After heal: B's Kratos saves the identity with the group put back (a
#     console page loaded before the removal), which both sites hold without
#     it; then the hub (A) reinstates the group
#     (goat_reinstate_identity_group) and grants it again by an identity_edit
#     directive, which B, the owner, carries out (ADR 1205 D6: the hub does
#     not edit an identity another site owns).
# Pass beyond the common conditions: HARNESS-X6-OLD absent at both sites after
# heal and after the stale save, one removal in each ledger, the other group
# kept, B's edit kept; after the reinstatement the group is back at both.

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

ledger() { kr "$1" "SELECT count(*) FROM goat_revocations WHERE kind='kratos.identity.group' AND action='$2'
                     AND subject_id='$(cat "$SCRATCH/id")/HARNESS-X6-OLD';"; }
old_absent() { jq -r 'index("HARNESS-X6-OLD") // "absent"' <<<"$(groups_of "$1")"; }

after_heal() {
  local id; id=$(cat "$SCRATCH/id")
  for s in a b; do
    expect_eq "$s: removed group stays removed" "$(old_absent "$s")" absent
    expect_eq "$s: removal events in the ledger" "$(ledger "$s" revoke)" 1
  done
  kapi b PATCH "/admin/identities/$id" \
    '[{"op":"replace","path":"/metadata_public","value":{"groups":["HARNESS-X6-OLD","HARNESS-X6-KEEP"]}}]' >/dev/null
  sync_all
  for s in a b; do
    expect_eq "$s: a stale save does not put the group back" "$(old_absent "$s")" absent
  done
  kr a "SELECT goat_reinstate_identity_group('$id', 'HARNESS-X6-OLD', 'hub-operator');" >/dev/null
  sync_all
  directive a identity_edit "$id" \
    '{"patch":[{"op":"add","path":"/metadata_public/groups/-","value":"HARNESS-X6-OLD"}]}' > "$SCRATCH/grant"
  sync_all
  apply_directives b
  sync_all
}

check() {
  local id g; id=$(cat "$SCRATCH/id")
  for s in a b; do
    g=$(groups_of "$s")
    expect_eq "$s: the reinstated group is back" "$(jq -r 'index("HARNESS-X6-OLD") != null' <<<"$g")" true
    expect_eq "$s: other group kept"             "$(jq -r 'index("HARNESS-X6-KEEP") != null' <<<"$g")" true
    expect_eq "$s: B's edit kept"                "$(kname "$s" "$id")" "K6 edited at B"
    expect_eq "$s: one reinstatement in the ledger" "$(ledger "$s" reinstate)" 1
  done
  expect_eq "b: the hub's grant carried out by the owner" "$(verdict b "$(cat "$SCRATCH/grant")")" "applied site_a"
}
