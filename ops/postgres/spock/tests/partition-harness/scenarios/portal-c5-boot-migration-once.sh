# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row P37. Class 5: a data migration that runs once, at the hub.
# Pass beyond the common conditions (inventory §10, "Migration applied once"):
# after the portal restarts at each site, a legacy handle-keyed machine grant
# and its custody stamp carry the custodian's anchor at both sites, and
# replication logged no exception or resolution for the rewrite.
#
# Driven by: the registry's own start fill, portal_start_normalize_custodians
# (registry schema version 7; RunStartFills, ops/goat-zenoh-portal/internal/
# registry/start_fills.go), which a portal runs at start: a machine_grants row
# keyed by a person's handle is rewritten to the person's slot anchor, and so
# is each slots.enrolled_by stamp that names the handle. Before the cut each
# site records its name and hub, as a start does, and A records such a legacy
# grant and enrols one machine under it through portal_enrol_slot. Here each site's portal restarts while the sites are cut
# off, so each rewrites the same rows. The design moves these backfills into a
# versioned migration run once at the hub (coordinated-upgrade.yml); until then
# both rewrites meet on heal. The portal's boot is not exercised, and the
# console's boot backfills (C30, C37) are not driven here; gate row I1 moves
# this scenario to the portal.

HANDLE="hm$(xid | cut -c1-8)"
EXPECT=""

seed() {
  reg_sites
  reg_pool 4
  reg_claim a "$HANDLE" > "$SCRATCH/anchor"
  reg a "INSERT INTO machine_grants (custodian, quota, affiliation, granted_by, granted_at, updated_at)
         VALUES ('$HANDLE', 2, 'harness-unit', 'partition-harness', $(now_s), $(now_s));"
  reg a "SELECT portal_enrol_slot('$(reg_claim a "$HANDLE-m1")', '$HANDLE', 'PROCESSOR', 'supervised', 'harness-unit', '');" > /dev/null
}
boot() { # boot <site>   the start fill a portal runs at start
  reg "$1" "SELECT grants, stamps, skipped FROM portal_start_normalize_custodians();" > /dev/null
}
write_a() { boot a; }
write_b() { sleep 1; boot b; }

check() {
  local s anchor; anchor="$(cat "$SCRATCH/anchor")"
  for s in a b; do
    expect_eq "$s: grants keyed by the anchor" "$(reg "$s" "SELECT count(*) FROM machine_grants WHERE custodian = '$anchor';")" 1
    expect_eq "$s: grants keyed by the handle" "$(reg "$s" "SELECT count(*) FROM machine_grants WHERE custodian = '$HANDLE';")" 0
    expect_eq "$s: machines stamped with the anchor" "$(reg "$s" "SELECT count(*) FROM slots WHERE enrolled_by = '$anchor';")" 1
  done
}
