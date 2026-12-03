# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Rows K2, C43. ADR 1205 D5, D6: an identity's owner moves only by the hub's
# transfer_owner, carried out by the current owner; a group removal (a
# revocation) may be made at any site. A owns the identity and is the hub.
# While cut off (or inside the replication delay) A transfers it to site_b
# (the hub's directive, carried out by A); a second later B, which has not
# seen the transfer, removes a group through its Kratos, which saves the
# whole identity row there.
#
# Pass beyond the common conditions: owner_site is site_b at both sites after
# heal, and the group is removed at both.

EMAIL="o2-$RUN@harness.test"
EXPECT="
b kratos resolution identities update_update:keep_local 1
"

seed() { kratos_create a "$EMAIL" "O2 person" '{"groups":["HARNESS-O2-OLD","HARNESS-O2-KEEP"]}' > "$SCRATCH/id"; }
write_a() {
  directive a transfer_owner "$(cat "$SCRATCH/id")" '{"site":"site_b"}' > "$SCRATCH/dir"
  apply_directives a
}
write_b() {
  sleep 1
  kapi b PATCH "/admin/identities/$(cat "$SCRATCH/id")" \
    '[{"op":"replace","path":"/metadata_public/groups","value":["HARNESS-O2-KEEP"]}]' >/dev/null
}

check() {
  local s id; id=$(cat "$SCRATCH/id")
  expect_eq "a: directive verdict" "$(verdict a "$(cat "$SCRATCH/dir")")" "applied site_a"
  for s in a b; do
    expect_eq "$s: owner_site" "$(kr "$s" "SELECT metadata_admin->>'owner_site' FROM identities WHERE id='$id';")" site_b
    expect_eq "$s: groups" "$(kr "$s" "SELECT metadata_public->'groups' FROM identities WHERE id='$id';")" '["HARNESS-O2-KEEP"]'
  done
}
