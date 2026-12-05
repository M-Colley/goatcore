# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row P8. Class 3: a delete is a revocation (design §3.1, ledger kind
# portal.vendor).
# Pass beyond the common conditions (inventory §10, "Org revoked at both sites
# after B's edit"): A offboards an org while cut off and B renames it; B's
# portal refuses the rename (409 not_owner_site, naming site_a: the org is A's,
# registry schema version 17) and B's row is unchanged; after heal the org row
# is gone and its slot is back in the pool at both sites, and each site's
# ledger holds the revocation. B's rename goes through the portal's own route,
# PATCH /api/orgs/{vendor} (reg_api).
#
# Driven by: SQL in the shape of deleteVendor's writes
# (ops/goat-zenoh-portal/internal/api/handlers.go): DeleteVendor's hard delete
# (internal/registry/registry.go) and RevokeAssignedSlot (slots.go); and, at
# B, an edit of the org's display name. Before the cut A claims a slot and
# registers the org on its anchor, as onboarding does. With the design's
# ledger in portal_registry (goat_revoke), the offboard goes through it.

SYS="ho$(xid | cut -c1-8)"
# B writes nothing, so nothing reaches A to meet the deleted row.
EXPECT=""

seed() {
  reg_sites; reg_pool 2
  reg_claim a "$SYS" > "$SCRATCH/anchor"
  reg_org a "$(cat "$SCRATCH/anchor")"
}
write_a() {
  local anchor; anchor="$(cat "$SCRATCH/anchor")"
  if [[ "$(reg a "SELECT to_regproc('goat_revoke') IS NOT NULL;")" == t ]]; then
    reg a "SELECT goat_revoke('portal.vendor', '$anchor', 'harness');" > /dev/null
  fi
  reg a "DELETE FROM vendors WHERE prefix = '$anchor';
         UPDATE slots SET assigned_to = NULL, revoked_at = $(now_s) WHERE slot_id = '$anchor';"
}
write_b() {
  sleep 1
  local anchor; anchor="$(cat "$SCRATCH/anchor")"
  reg_api b PATCH "/api/orgs/$anchor" '{"display_name": "edited at b"}' > "$SCRATCH/b"
  reg b "SELECT display_name FROM vendors WHERE prefix = '$anchor';" > "$SCRATCH/b.name"
}

check() {
  local s anchor; anchor="$(cat "$SCRATCH/anchor")"
  expect_eq "b: B's rename" "$(cat "$SCRATCH/b")" "409 not_owner_site"
  expect_eq "b: the refusal names the owner" "$(grep -c 'site site_a' "$SCRATCH/reg_api.message")" 1
  expect_eq "b: the org's name at B after its refused rename" "$(cat "$SCRATCH/b.name")" "$anchor"
  for s in a b; do
    expect_eq "$s: org rows for $anchor" "$(reg "$s" "SELECT count(*) FROM vendors WHERE prefix = '$anchor';")" 0
    expect_eq "$s: $anchor back in the pool" \
      "$(reg "$s" "SELECT count(*) FROM slots WHERE slot_id = '$anchor' AND assigned_to IS NULL AND revoked_at IS NOT NULL;")" 1
    expect_eq "$s: ledger rows for $anchor" "$(reg_ledger "$s" portal.vendor "$anchor")" 1
  done
}
