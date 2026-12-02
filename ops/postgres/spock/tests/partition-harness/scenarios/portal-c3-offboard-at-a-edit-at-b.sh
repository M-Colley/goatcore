# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row P8. Class 3: a delete is a revocation (design §3.1, ledger kind
# portal.vendor).
# Pass beyond the common conditions (inventory §10, "Org revoked at both sites
# after B's edit"): A offboards an org while cut off and B edits it; after heal
# the org row is gone and its slot is back in the pool at both sites, and each
# site's ledger holds the revocation.
#
# Driven by: SQL in the shape of deleteVendor's writes
# (ops/goat-zenoh-portal/internal/api/handlers.go): DeleteVendor's hard delete
# (internal/registry/registry.go) and RevokeAssignedSlot (slots.go); and, at
# B, an edit of the org's display name. Before the cut A claims a slot and
# registers the org on its anchor, as onboarding does. With the design's
# ledger in portal_registry (goat_revoke), the offboard goes through it.

SYS="ho$(xid | cut -c1-8)"
# B's edit reaches A after A deleted the org: it finds no row to change and is
# logged.
EXPECT="a portal_registry exception vendors UPDATE:other 1"

seed() {
  reg_pool 2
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
  reg b "UPDATE vendors SET display_name = 'edited at b' WHERE prefix = '$(cat "$SCRATCH/anchor")';"
}

check() {
  local s anchor; anchor="$(cat "$SCRATCH/anchor")"
  for s in a b; do
    expect_eq "$s: org rows for $anchor" "$(reg "$s" "SELECT count(*) FROM vendors WHERE prefix = '$anchor';")" 0
    expect_eq "$s: $anchor back in the pool" \
      "$(reg "$s" "SELECT count(*) FROM slots WHERE slot_id = '$anchor' AND assigned_to IS NULL AND revoked_at IS NOT NULL;")" 1
    expect_eq "$s: ledger rows for $anchor" "$(reg_ledger "$s" portal.vendor "$anchor")" 1
  done
}
