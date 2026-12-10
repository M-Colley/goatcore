# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row P9. Rule X3: an invariant across rows, checked at write time.
# Pass beyond the common conditions (inventory §10, "Over-quota custodian in
# the queue"): a custodian with a machine quota of 1 enrols one machine at each
# site while cut off; each site's quota check passes on its own rows; after
# heal both machines are kept (never auto-undone) and the custodian is one
# entry in the resolution queue at each site.
#
# Driven by: SQL in the shape of RecordMachineEnrollment's quota check, then
# its stamp through the registry's own portal_enrol_slot
# (ops/goat-zenoh-portal/internal/registry/machines.go), the write behind
# POST /api/machines/enroll. The quarantine count is left out: no machine here
# is quarantined. Each site claims its slot in its own range before the cut
# (a slot's enrolment is written at the site that owns it), so the slot claim
# (class 2, portal-c2-machine-enroll-both-sides) is not part of this scenario.
# The portal's own handler is not exercised.

CUSTODIAN="hq$(xid | cut -c1-8)"
A_SYS="$CUSTODIAN-ma"
B_SYS="$CUSTODIAN-mb"
EXPECT=""

seed() {
  reg_pool 4
  reg a "INSERT INTO machine_grants (custodian, quota, affiliation, granted_by, granted_at, updated_at)
         VALUES ('$CUSTODIAN', 1, 'harness-unit', 'partition-harness', $(now_s), $(now_s));"
  reg_claim a "$A_SYS" > "$SCRATCH/slot-a"
  sync_all
  reg_claim b "$B_SYS" > "$SCRATCH/slot-b"
  sync_all
}
enrol() { # enrol <site> <slot id>   the quota check, then the stamp
  local quota used
  quota="$(reg "$1" "SELECT coalesce((SELECT quota FROM machine_grants WHERE custodian = '$CUSTODIAN'), 0);")"
  used="$(reg "$1" "SELECT count(*) FROM slots WHERE enrolled_by = '$CUSTODIAN' AND revoked_at IS NULL AND slot_id != '$2';")"
  if ((used >= quota)); then echo "refused: quota exhausted"; return 0; fi
  reg_do "$1" enrolled "SELECT portal_enrol_slot('$2', '$CUSTODIAN', 'PROCESSOR', 'supervised', 'harness-unit', '');"
}
write_a() { enrol a "$(cat "$SCRATCH/slot-a")" > "$SCRATCH/a"; }
write_b() { enrol b "$(cat "$SCRATCH/slot-b")" > "$SCRATCH/b"; }

check() {
  local s
  for s in a b; do
    expect_eq "$s: enrolment while cut off" "$(cat "$SCRATCH/$s")" enrolled
  done
  for s in a b; do
    expect_eq "$s: live machines in $CUSTODIAN's custody" \
      "$(reg "$s" "SELECT count(*) FROM slots WHERE enrolled_by = '$CUSTODIAN' AND revoked_at IS NULL;")" 2
    expect_eq "$s: queue entries for $CUSTODIAN" "$(queue_entries "$s" portal_registry machine_grants "$CUSTODIAN")" 1
  done
}
