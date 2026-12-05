# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row P36. Class 5: a bulk write that runs at the hub only.
# Pass beyond the common conditions (inventory §10, "Pool rows identical; no
# exception"): after the portal starts at each site, the slot pool is the same
# rows at both sites and replication logged no exception or resolution for it.
#
# Driven by: the portal's own InitializeSlotPool
# (ops/goat-zenoh-portal/internal/registry/slots.go), which cmd/portal/main.go
# calls at every start, run at each site through the harness's portal helper
# (reg_portal in ../admin-stores.sh). The hub is A, as the installer records
# it at both sites (../run.sh). Each site's portal starts while the sites are
# cut off, as a site rebuilt or first started during a cut does. The hub bakes
# the pool; B bakes nothing and receives the hub's pool after heal.

SALT="harness-$(xid | cut -c1-8)"
EXPECT=""

seed() { reg_sites; }
write_a() { reg_portal a slot-pool "$SALT" 4 > "$SCRATCH/a"; }
write_b() { sleep 1; reg_portal b slot-pool "$SALT" 4 > "$SCRATCH/b"; }

check() {
  local pool="SELECT string_agg(slot_id || ':' || idx, ',' ORDER BY idx) FROM slots;"
  expect_eq "a: slots the hub baked" "$(cat "$SCRATCH/a")" 4
  expect_eq "b: slots B baked" "$(cat "$SCRATCH/b")" 0
  expect_eq "slot pool equal at both sites" "$(reg a "$pool" | md5sum)" "$(reg b "$pool" | md5sum)"
  expect_eq "a: slots in the pool" "$(reg a "SELECT count(*) FROM slots;")" 4
}
