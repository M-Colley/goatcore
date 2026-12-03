# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row P36. Class 5: a bulk write that runs at the hub only.
# Pass beyond the common conditions (inventory §10, "Pool rows identical; no
# exception"): after the portal starts at each site, the slot pool is the same
# rows at both sites and replication logged no exception or resolution for it.
#
# Driven by: SQL in the shape of InitializeSlotPool
# (ops/goat-zenoh-portal/internal/registry/slots.go), which cmd/portal/main.go
# calls at every boot: when slots is empty it inserts one row per index, the
# anchor the first 32 hex characters of sha256("<salt>:<k>"). Here each site's
# portal starts while the sites are cut off, as a site rebuilt or first started
# during a cut does. The design bakes the pool once at the hub and the other
# sites receive it; until then each site bakes its own copy, and the second
# copy collides on heal. The portal's boot is not exercised; gate row I1 moves
# this scenario to the portal.

SALT="harness-$(xid | cut -c1-8)"
EXPECT=""

boot() { # boot <site>   InitializeSlotPool with a pool of four
  local k sql=""
  [[ "$(reg "$1" "SELECT count(*) FROM slots;")" == 0 ]] || return 0
  for k in 0 1 2 3; do
    sql+="INSERT INTO slots (slot_id, idx) VALUES ('$(printf '%s:%s' "$SALT" "$k" | sha256sum | cut -c1-32)', $k);"
  done
  reg "$1" "BEGIN; $sql COMMIT;" > /dev/null
}
write_a() { boot a; }
write_b() { sleep 1; boot b; }

check() {
  local pool="SELECT string_agg(slot_id || ':' || idx, ',' ORDER BY idx) FROM slots;"
  expect_eq "slot pool equal at both sites" "$(reg a "$pool" | md5sum)" "$(reg b "$pool" | md5sum)"
  expect_eq "a: slots in the pool" "$(reg a "SELECT count(*) FROM slots;")" 4
}
