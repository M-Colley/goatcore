# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row P12. Rule X6: a privilege removed by editing a row other writes also
# rewrite.
# Pass beyond the common conditions (inventory §10, "network_admin off at both
# sites"): while cut off, A removes a custodian's network_admin entitlement and
# B changes the same custodian's machine quota; after heal network_admin is off
# at both sites.
#
# Driven by: SQL in the shape of the registry's SetNetworkAdmin at A and
# SetMachineQuota at B (ops/goat-zenoh-portal/internal/registry/machines.go),
# the writes behind POST /api/machines/grant. The portal's own handler is not
# exercised. With the design's ledger in portal_registry (goat_revoke, ledger
# kind portal.network_admin), the removal also writes its ledger row.

C="h$(xid | cut -c1-9)"
# Only B logs the conflict: A applies B's later row as it arrives.
EXPECT="b portal_registry resolution machine_grants update_update:keep_local 1"

seed() {
  reg a "INSERT INTO machine_grants (custodian, quota, affiliation, site, network_admin, granted_by, granted_at, updated_at)
         VALUES ('$C', 2, 'harness-unit', 'site_a', 1, 'partition-harness', $(now_s), $(now_s));"
}
write_a() {
  if [[ "$(reg a "SELECT to_regproc('goat_revoke') IS NOT NULL;")" == t ]]; then
    reg a "SELECT goat_revoke('portal.network_admin', '$C', 'site_a');" > /dev/null
  fi
  reg a "UPDATE machine_grants SET network_admin = 0, granted_by = 'site_a', updated_at = $(now_s) WHERE custodian = '$C';"
}
write_b() {
  sleep 1
  reg b "INSERT INTO machine_grants (custodian, quota, granted_by, granted_at, updated_at)
         VALUES ('$C', 5, 'site_b', $(now_s), $(now_s))
         ON CONFLICT (custodian) DO UPDATE SET quota = excluded.quota, granted_by = excluded.granted_by,
                                               updated_at = excluded.updated_at;"
}

check() {
  local s
  for s in a b; do
    expect_eq "$s: network_admin for $C" "$(reg "$s" "SELECT network_admin FROM machine_grants WHERE custodian = '$C';")" 0
  done
}
