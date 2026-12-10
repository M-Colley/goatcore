# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# ADR 1205 D3, override 1: the hub's change takes precedence over the owner's.
# Site B owns the identity. Cut off, B edits it and the hub (A) issues an
# identity_edit directive. A cannot carry it out (not the owner). After heal,
# B's timer carries it out, so the hub's value is the last write at both sites
# and one Kratos ever wrote the identity. A second directive whose patch
# Kratos rejects is recorded failed at the owner, not applied.

EMAIL="h2-$RUN@harness.test"
EXPECT=""

seed() { kratos_create b "$EMAIL" "H2 person" > "$SCRATCH/id"; }
write_b() { kapi b PATCH "/admin/identities/$(cat "$SCRATCH/id")" '[{"op":"replace","path":"/traits/name","value":"H2 edited by owner"}]' >/dev/null; }
write_a() {
  directive a identity_edit "$(cat "$SCRATCH/id")" \
    '{"patch":[{"op":"replace","path":"/traits/name","value":"H2 set by the hub"}]}' > "$SCRATCH/dir"
  directive a identity_edit "$(cat "$SCRATCH/id")" \
    '{"patch":[{"op":"test","path":"/traits/name","value":"H2 not this name"}]}' > "$SCRATCH/dir-bad"
  apply_directives a
}
# B's run exits 2, as it does whenever a directive fails: one is rejected here.
after_heal() { apply_directives b || [[ $? == 2 ]]; }

check() {
  local id d; id=$(cat "$SCRATCH/id"); d=$(cat "$SCRATCH/dir")
  expect_eq "a: directive verdict" "$(verdict a "$d")" "not_owner site_a"
  expect_eq "b: directive verdict" "$(verdict b "$d")" "applied site_a"
  expect_eq "b: a directive Kratos rejects" "$(verdict b "$(cat "$SCRATCH/dir-bad")")" "failed site_a"
  for s in a b; do expect_eq "$s: name" "$(kname "$s" "$id")" "H2 set by the hub"; done
}
