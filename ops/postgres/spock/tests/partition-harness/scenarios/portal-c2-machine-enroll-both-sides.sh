# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row P9. Class 2: changes to an owned record.
# Pass beyond the common conditions (inventory §10, "Two machines on two
# anchors"): while cut off, one custodian enrols a machine at each site; after
# heal the two machines hold two different anchors at both sites, each stamped
# with its custodian.
#
# Driven by: SQL in the shape of enrollMachine's writes
# (ops/goat-zenoh-portal/internal/api/machine_enroll.go): the slot claim
# (reg_claim in ../admin-stores.sh, as AllocateSlot) and then
# RecordMachineEnrollment's stamp (internal/registry/machines.go). Before the
# cut A records the custodian's machine grant, as SetMachineGrant leaves it.
# The custodian quota is row X3 (portal-x3-quota-both-sides), not this one.
#
# The scenario drives SQL in the store's shape with the design's filter: once
# slot_ranges exists, each claim stays in its own range whether or not the
# portal's own handler filters. The portal's handler is not exercised; gate
# row I1 moves this scenario to the portal API.

CUSTODIAN="hc$(xid | cut -c1-8)"
A_SYS="$CUSTODIAN-ma"
B_SYS="$CUSTODIAN-mb"
EXPECT=""

seed() {
  reg_pool 4
  reg a "INSERT INTO machine_grants (custodian, quota, affiliation, granted_by, granted_at, updated_at)
         VALUES ('$CUSTODIAN', 4, 'harness-unit', 'partition-harness', $(now_s), $(now_s));"
}
enrol() { # enrol <site> <machine handle>
  local slot
  slot="$(reg_claim "$1" "$2")"
  echo "$slot"
  [[ "$slot" == refused* ]] && return 0
  reg "$1" "UPDATE slots SET enrolled_by = '$CUSTODIAN', node_class = 'PROCESSOR', autonomy = 'supervised',
              affiliation = 'harness-unit', enrolled_at = $(now_s)
            WHERE slot_id = '$slot';"
}
write_a() { enrol a "$A_SYS" > "$SCRATCH/a"; }
write_b() { enrol b "$B_SYS" > "$SCRATCH/b"; }

check() {
  local s sys
  for s in a b; do
    expect_eq "$s: enrolment while cut off" "$(grep -q '^refused' "$SCRATCH/$s" && cat "$SCRATCH/$s" || echo enrolled)" enrolled
  done
  for s in a b; do
    for sys in "$A_SYS" "$B_SYS"; do
      expect_eq "$s: live slots held by $sys, in $CUSTODIAN's custody" \
        "$(reg "$s" "SELECT count(*) FROM slots WHERE assigned_to = '$sys' AND enrolled_by = '$CUSTODIAN' AND revoked_at IS NULL;")" 1
    done
  done
  expect_eq "the two machines took one anchor" "$(cmp -s "$SCRATCH/a" "$SCRATCH/b" && echo yes || echo no)" no
}
