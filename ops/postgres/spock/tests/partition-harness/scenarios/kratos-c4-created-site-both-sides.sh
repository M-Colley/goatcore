# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Rows K1, K9, C41, class 4. ADR 1237: a site's extract asks which site
# created each person, and ownership can move. metadata_admin.created_site
# (hub-authority/kratos.sql, docs/design/phoenix-provenance.md §2) is written
# once by goat_owner_stamp at the creating site and kept by goat_owner_only
# at every site; it travels with the replicated identities row.
#
# Driven by: Kratos's admin API (POST /admin/identities, as `goat admin
# onboard` and operator-onboard.yml send it), the hub's transfer_owner
# directive, goat_identity_resave (the identity_resave directive's function)
# and a Kratos JSON PATCH of metadata_admin.
#   Before the cut A creates identity P.
#   A, cut off: the hub (A) transfers P to site_b.
#   B, cut off: B creates identity Q.
#   After heal: B carries out the transfer, re-issues P as its new owner, and
#   replaces P's metadata_admin through Kratos without created_site.
# Pass beyond the common conditions: at both sites P has created_site site_a
# and owner_site site_b, and Q has created_site site_b.

EMAIL_P="cs-p-$RUN@harness.test"
EMAIL_Q="cs-q-$RUN@harness.test"
EXPECT=""

seed() { kratos_create a "$EMAIL_P" "CS created at A" > "$SCRATCH/p"; }
write_a() {
  directive a transfer_owner "$(cat "$SCRATCH/p")" '{"site":"site_b"}' > "$SCRATCH/dir"
  apply_directives a
}
write_b() { kratos_create b "$EMAIL_Q" "CS created at B" > "$SCRATCH/q"; }
after_heal() {
  local p; p=$(cat "$SCRATCH/p")
  apply_directives b
  kr b "SELECT goat_identity_resave('$p');" > "$SCRATCH/resave" 2>&1 || true
  kapi b PATCH "/admin/identities/$p" '[{"op":"replace","path":"/metadata_admin","value":{"note":"cs"}}]' >/dev/null
  sync_all
}

check() {
  local p q s; p=$(cat "$SCRATCH/p"); q=$(cat "$SCRATCH/q")
  if [[ "$(cat "$SCRATCH/resave")" =~ ^[0-9]+$ ]]; then ok "b: the new owner re-issued P"
  else fail "b: goat_identity_resave at the new owner: $(head -c 200 "$SCRATCH/resave")"; fi
  for s in a b; do
    expect_eq "$s: P created_site, owner_site" \
      "$(kr "$s" "SELECT (metadata_admin->>'created_site') || ' ' || (metadata_admin->>'owner_site') FROM identities WHERE id = '$p';")" "site_a site_b"
    expect_eq "$s: P metadata_admin note (B's PATCH applied)" "$(kr "$s" "SELECT metadata_admin->>'note' FROM identities WHERE id = '$p';")" cs
    expect_eq "$s: Q created_site, owner_site" \
      "$(kr "$s" "SELECT (metadata_admin->>'created_site') || ' ' || (metadata_admin->>'owner_site') FROM identities WHERE id = '$q';")" "site_b site_b"
  done
}
