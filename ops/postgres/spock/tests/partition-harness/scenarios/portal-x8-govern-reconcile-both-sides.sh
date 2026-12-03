# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row P38. Rule X8: writes made automatically at every site with random ids.
# Pass beyond the common conditions (inventory §10, "One nomination row"):
# while cut off, the govern reconcile timer runs at each site and nominates the
# same first member of a zero-admin org; after heal the org has one active
# nomination for that member at both sites.
#
# Driven by: SQL in the shape of reconcileFirstMember
# (ops/goat-zenoh-portal/internal/api/govern_seed.go) through the registry's
# NominateGovernAdmin (internal/registry/govern.go): it nominates only when the
# org has no active row for the member, under an id "gadm-" and random hex. The
# portal's own code is not exercised; the design's derived id,
# hash(org, identity), is I1's, and this scenario moves to the portal's code
# with it.

ORG="h$(xid | cut -c1-8)"
WHO="$(xid)"
EXPECT=""

reconcile() { # reconcile <site>   one timer pass at that site
  if [[ "$(reg "$1" "SELECT count(*) FROM govern_admins WHERE org = '$ORG' AND identity_id = '$WHO' AND status = 'active';")" == 0 ]]; then
    reg "$1" "INSERT INTO govern_admins (id, org, identity_id, nominated_by, created_at)
              VALUES ('gadm-$(xid)', '$ORG', '$WHO', 'system:govern-first-member', $(now_s));"
  fi
}
write_a() { reconcile a; }
write_b() { reconcile b; }

check() {
  local s
  for s in a b; do
    expect_eq "$s: active nominations of $WHO in $ORG" \
      "$(reg "$s" "SELECT count(*) FROM govern_admins WHERE org = '$ORG' AND identity_id = '$WHO' AND status = 'active';")" 1
  done
}
