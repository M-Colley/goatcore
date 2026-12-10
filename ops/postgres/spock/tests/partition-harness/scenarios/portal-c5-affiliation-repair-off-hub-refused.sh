# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Inventory row P13. Class 5: the grant half of a machine affiliation repair
# runs at the hub only, and is refused elsewhere (gate row I6; design
# island-mode-multi-writer.md §5.2, schema version 12). The hub is A, as the
# installer records it at both sites (../run.sh). Before the cut A records a
# custodian's grant under the old spelling. While cut off, B is asked to
# repair it, and A repairs it.
#
# Driven by: SQL through the registry's own portal_repair_grant_affiliation,
# the grant half of RepairAffiliations' apply
# (ops/goat-zenoh-portal/internal/registry/affiliation_repair.go), the write
# behind POST /api/machines/affiliation/repair.
#
# Pass beyond the common conditions: the repair at B is refused as one made
# away from the hub; after heal the grant holds the repaired spelling at both
# sites.

CUSTODIAN="hr-off-$(xid | cut -c1-8)"
OLD="harness unit"
NEW="harness-unit"
EXPECT=""

seed() {
  reg_sites
  reg a "INSERT INTO machine_grants (custodian, quota, affiliation, granted_by, granted_at, updated_at)
         VALUES ('$CUSTODIAN', 4, '$OLD', 'partition-harness', $(now_s), $(now_s));"
  sync_all
}
write_a() { reg_do a repaired "SELECT portal_repair_grant_affiliation('$CUSTODIAN', '$OLD', '$NEW');" > "$SCRATCH/a"; }
write_b() { reg_do b repaired "SELECT portal_repair_grant_affiliation('$CUSTODIAN', '$OLD', '$NEW');" > "$SCRATCH/b"; }

c5r_refused_as() { # c5r_refused_as <file> <reason>  -> "refused" when the file records a refusal with that reason, else what it holds
  if grep -q "^refused:.* $2" "$1"; then echo refused; else cat "$1"; fi
}
check() {
  local s
  expect_eq "a: the hub repairs the grant" "$(cat "$SCRATCH/a")" repaired
  expect_eq "b: B repairs the grant" \
    "$(c5r_refused_as "$SCRATCH/b" "is repaired only at the hub")" refused
  for s in a b; do
    expect_eq "$s: $CUSTODIAN's grant spelling" \
      "$(reg "$s" "SELECT affiliation FROM machine_grants WHERE custodian = '$CUSTODIAN';")" "$NEW"
  done
}
