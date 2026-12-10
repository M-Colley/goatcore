# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row P13. Class 5: a bulk write that runs at the hub only, after heal.
# Pass beyond the common conditions (inventory §10, "Repair runs at the hub
# only"): the repair runs at the hub (site A) after heal, nothing runs at B,
# and the repaired spelling is the value at both sites. Its audit event is at
# the hub alone: audit_events is a local table from schema version 5 (design
# §3.2, inventory P41), so B holds none.
#
# Driven by: SQL through the registry's own functions, as RepairAffiliations'
# apply (ops/goat-zenoh-portal/internal/registry/affiliation_repair.go), the
# write behind POST /api/machines/affiliation/repair, calls them: in one
# transaction portal_repair_grant_affiliation rewrites the custodian's grant,
# portal_restamp_affiliation re-stamps each of their machines from the source
# spelling to the target, and one audit event is written. Before the cut A
# records the grant and enrols two machines under the old spelling through
# portal_enrol_slot. The portal's handler is not
# exercised; gate row I1 moves this scenario to the portal API.

CUSTODIAN="hr$(xid | cut -c1-8)"
OLD="harness unit"
NEW="harness-unit"
EXPECT=""

seed() {
  local sys
  reg_sites
  reg_pool 4
  reg a "INSERT INTO machine_grants (custodian, quota, affiliation, granted_by, granted_at, updated_at)
         VALUES ('$CUSTODIAN', 4, '$OLD', 'partition-harness', $(now_s), $(now_s));"
  for sys in "$CUSTODIAN-m1" "$CUSTODIAN-m2"; do
    reg a "SELECT portal_enrol_slot('$(reg_claim a "$sys")', '$CUSTODIAN', 'PROCESSOR', 'supervised', '$OLD', '');" >/dev/null
  done
}
after_heal() {
  reg a "BEGIN;
         SELECT portal_repair_grant_affiliation('$CUSTODIAN', '$OLD', '$NEW');
         SELECT portal_restamp_affiliation(slot_id, '$OLD', '$NEW', 'partition-harness')
           FROM slots WHERE enrolled_by = '$CUSTODIAN' AND affiliation = '$OLD';
         INSERT INTO audit_events (occurred_at, actor, action, target, details)
           VALUES ($(now_s), 'partition-harness', 'affiliation-repair', '$CUSTODIAN', '{}');
         COMMIT;" > /dev/null
}

check() {
  local s want
  for s in a b; do
    expect_eq "$s: $CUSTODIAN's grant spelling" \
      "$(reg "$s" "SELECT affiliation FROM machine_grants WHERE custodian = '$CUSTODIAN';")" "$NEW"
    expect_eq "$s: machines under the repaired spelling" \
      "$(reg "$s" "SELECT count(*) FROM slots WHERE enrolled_by = '$CUSTODIAN' AND affiliation = '$NEW';")" 2
    want=0; [[ "$s" == a ]] && want=1
    expect_eq "$s: repair audit events (a local table)" \
      "$(reg "$s" "SELECT count(*) FROM audit_events WHERE action = 'affiliation-repair' AND target = '$CUSTODIAN';")" "$want"
  done
}
