# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row P37. Class 5: a data migration that runs once, at the hub.
# Pass beyond the common conditions (inventory §10, "Migration applied once"):
# after the portal restarts at each site, a legacy handle-keyed machine grant
# and its custody stamp carry the custodian's anchor at both sites, and
# replication logged no exception or resolution for the rewrite.
#
# Driven by: the portal's own start fills (RunStartFills,
# ops/goat-zenoh-portal/internal/registry/start_fills.go, schema version 7),
# which cmd/portal/main.go runs at every start after recording its site, run
# at each site through the harness's portal helper (reg_portal in
# ../admin-stores.sh). A machine_grants row keyed by a person's handle is
# rewritten to the person's slot anchor, and so is each slots.enrolled_by stamp
# that names the handle. The hub is A, as the installer records it at both
# sites (../run.sh). Before the cut A records such a legacy grant and one
# machine under it, enrolled through portal_enrol_slot. Here each site's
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
  reg_enrol a "$(reg_claim a "$HANDLE-m1")" "$HANDLE" > /dev/null
}
boot() { reg_portal "$1" start-fills > "$SCRATCH/fills-$1"; }
write_a() { boot a; }
write_b() { sleep 1; boot b; }

check() {
  local s anchor; anchor="$(cat "$SCRATCH/anchor")"
  expect_eq "a: rows the hub rewrote" "$(cat "$SCRATCH/fills-a")" "labels=0 grants=1 stamps=1"
  expect_eq "b: rows B rewrote" "$(cat "$SCRATCH/fills-b")" "labels=0 grants=0 stamps=0"
  for s in a b; do
    expect_eq "$s: grants keyed by the anchor" "$(reg "$s" "SELECT count(*) FROM machine_grants WHERE custodian = '$anchor';")" 1
    expect_eq "$s: grants keyed by the handle" "$(reg "$s" "SELECT count(*) FROM machine_grants WHERE custodian = '$HANDLE';")" 0
    expect_eq "$s: machines stamped with the anchor" "$(reg "$s" "SELECT count(*) FROM slots WHERE enrolled_by = '$anchor';")" 1
  done
}
