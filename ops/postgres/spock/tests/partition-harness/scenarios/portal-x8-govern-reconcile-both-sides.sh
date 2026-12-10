# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row P38. Rule X8: writes made automatically at every site with random ids.
# Pass beyond the common conditions (inventory §10, "One nomination row"):
# while cut off, the govern reconcile timer runs at each site and nominates the
# same first member of a zero-admin org; after heal the org has one active
# nomination for that member at both sites.
#
# Driven by: the portal's own NominateGovernAdmin
# (ops/goat-zenoh-portal/internal/registry/govern.go) as reconcileFirstMember
# (internal/api/govern_seed.go) calls it, with the portal's own nominator, run
# at each site (reg_go govern-first-member). The id of that nomination is
# GovernAdminIDFor, a hash of org and identity, so both sites insert the same
# row: Spock records the second insert of it at each site as insert_exists.

ORG="h$(xid | cut -c1-8)"
WHO="$(xid)"
EXPECT="a portal_registry resolution govern_admins insert_exists:apply_remote 1
b portal_registry resolution govern_admins insert_exists:keep_local 1"

write_a() { reg_go a govern-first-member "$ORG" "$WHO" > "$SCRATCH/a"; }
write_b() { reg_go b govern-first-member "$ORG" "$WHO" > "$SCRATCH/b"; }

check() {
  local s
  for s in a b; do
    expect_eq "$s: the reconcile nominated $WHO while cut off" "$(grep -c '^gadm-' "$SCRATCH/$s")" 1
    expect_eq "$s: active nominations of $WHO in $ORG" \
      "$(reg "$s" "SELECT count(*) FROM govern_admins WHERE org = '$ORG' AND identity_id = '$WHO' AND status = 'active';")" 1
  done
}
