# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Rows P37 and P45. Class 5: a data migration that runs once, at the hub.
# Pass beyond the common conditions (inventory §10, "Migration applied once"):
# after the portal restarts at each site, a legacy handle-keyed machine grant,
# its custody stamp and the leaf minted for the machine
# (slot_leaves.issued_for_custodian) carry the custodian's anchor at both
# sites, B's start left B's leaf keyed by the handle, and replication logged
# no exception or resolution for the rewrite.
#
# Driven by: the portal's own start fills (RunStartFills,
# ops/goat-zenoh-portal/internal/registry/start_fills.go, schema version 7),
# which cmd/portal/main.go runs at every start after recording its site, run
# at each site through the harness's portal helper (reg_portal in
# ../admin-stores.sh). A machine_grants row keyed by a person's handle is
# rewritten to the person's slot anchor, and so is each slots.enrolled_by stamp
# that names the handle. The hub is A, as the installer records it at both
# sites (../run.sh). Before the cut A records such a legacy grant and one
# machine under it, enrolled through portal_enrol_slot, with a leaf minted for
# that machine by the portal's RecordSlotLeaf (harness-schema leaf), which
# copies the slot's handle-keyed enrolled_by. Here each site's
# portal restarts while the sites are cut off: the hub rewrites the rows, B
# writes nothing, and the hub's rewrite reaches B on heal. The console's boot
# backfills (C30, C37) are not driven here.

HANDLE="hm$(xid | cut -c1-8)"
EXPECT=""

seed() {
  reg_sites
  reg_pool 4
  reg_claim a "$HANDLE" > "$SCRATCH/anchor"
  reg a "INSERT INTO machine_grants (custodian, quota, affiliation, granted_by, granted_at, updated_at)
         VALUES ('$HANDLE', 2, 'harness-unit', 'partition-harness', $(now_s), $(now_s));"
  reg_claim a "$HANDLE-m1" > "$SCRATCH/machine"
  reg_enrol a "$(cat "$SCRATCH/machine")" "$HANDLE" > /dev/null
  reg_portal a leaf "$(cat "$SCRATCH/machine")" 365 > /dev/null
}
boot() { reg_portal "$1" start-fills > "$SCRATCH/fills-$1"; }
leaf_custodian() { reg "$1" "SELECT string_agg(issued_for_custodian, ',') FROM slot_leaves WHERE slot_id = '$(cat "$SCRATCH/machine")' AND serial <> '';"; }
write_a() { boot a; }
write_b() { sleep 1; boot b; leaf_custodian b > "$SCRATCH/leaf-b-after-b-start"; }

check() {
  local s anchor; anchor="$(cat "$SCRATCH/anchor")"
  expect_eq "a: rows the hub rewrote" "$(cat "$SCRATCH/fills-a")" "labels=0 grants=1 stamps=1"
  expect_eq "b: rows B rewrote" "$(cat "$SCRATCH/fills-b")" "labels=0 grants=0 stamps=0"
  expect_eq "b: B's leaf after B's own start" "$(cat "$SCRATCH/leaf-b-after-b-start")" "$HANDLE"
  for s in a b; do
    expect_eq "$s: grants keyed by the anchor" "$(reg "$s" "SELECT count(*) FROM machine_grants WHERE custodian = '$anchor';")" 1
    expect_eq "$s: grants keyed by the handle" "$(reg "$s" "SELECT count(*) FROM machine_grants WHERE custodian = '$HANDLE';")" 0
    expect_eq "$s: machines stamped with the anchor" "$(reg "$s" "SELECT count(*) FROM slots WHERE enrolled_by = '$anchor';")" 1
    expect_eq "$s: the machine's leaf keyed by the anchor" "$(leaf_custodian "$s")" "$anchor"
  done
}
