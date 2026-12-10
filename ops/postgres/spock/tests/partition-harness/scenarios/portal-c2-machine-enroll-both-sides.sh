# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row P9. Class 2: changes to an owned record.
# Pass beyond the common conditions (inventory §10, "Two machines on two
# anchors"): while cut off, one custodian enrols a machine at each site; after
# heal the two machines hold two different anchors at both sites, each stamped
# with its custodian.
#
# Driven by: the portal's own claim and enrolment rules. The sites record
# their names and site_a as hub (reg_sites), the hub writes the pool and the
# ranges site_a:0-1 and site_b:2-3 (reg_hub_pool, reg_ranges), and before the
# cut A records the custodian's machine grant, as SetMachineGrant leaves it.
# Each enrolment is enrollMachine's two steps: AllocateSlot's claim
# (reg_claim_idx in ../admin-stores.sh, through portal_slot_claimable) and
# RecordMachineEnrollment's stamp (reg_enrol, through portal_enrol_slot). The
# HTTP handler is not exercised. The custodian quota is row X3
# (portal-x3-quota-both-sides), not this one.

CUSTODIAN="hc$(xid | cut -c1-8)"
A_SYS="$CUSTODIAN-ma"
B_SYS="$CUSTODIAN-mb"
EXPECT=""

seed() {
  reg_sites
  reg_hub_pool 4
  reg_ranges a:0-1 b:2-3
  reg a "INSERT INTO machine_grants (custodian, quota, affiliation, granted_by, granted_at, updated_at)
         VALUES ('$CUSTODIAN', 4, 'harness-unit', 'partition-harness', $(now_s), $(now_s));"
}
enrol() { # enrol <site> <machine handle>  -> "<idx> enrolled", or "refused: <reason>"
  local idx
  idx="$(reg_claim_idx "$1" "$2")"
  [[ -n "$idx" ]] || { echo "refused: no claimable slot"; return 0; }
  echo "$idx $(reg_enrol "$1" "$(reg_slot_at "$1" "$idx")" "$CUSTODIAN")"
}
write_a() { enrol a "$A_SYS" > "$SCRATCH/a"; }
write_b() { enrol b "$B_SYS" > "$SCRATCH/b"; }

check() {
  local s sys
  for s in a b; do
    expect_eq "$s: enrolment while cut off" "$(cut -d' ' -f2- "$SCRATCH/$s")" enrolled
  done
  for s in a b; do
    for sys in "$A_SYS" "$B_SYS"; do
      expect_eq "$s: live slots held by $sys, in $CUSTODIAN's custody" \
        "$(reg "$s" "SELECT count(*) FROM slots WHERE assigned_to = '$sys' AND enrolled_by = '$CUSTODIAN' AND revoked_at IS NULL;")" 1
    done
  done
  expect_eq "the two machines took one slot" "$(cmp -s "$SCRATCH/a" "$SCRATCH/b" && echo yes || echo no)" no
  for s in a b; do
    expect_eq "$s: the slot site $s enrolled is in its own range" \
      "$(reg a "SELECT portal_slot_owner($(cut -d' ' -f1 "$SCRATCH/$s"));")" "site_$s"
  done
}
