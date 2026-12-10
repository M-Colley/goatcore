# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row P42. Class 5: each site renders its router config from its own registry.
# Pass beyond the common conditions (inventory §10, "Router config equal at
# both sites"): while cut off, A approves one org and B another, and each
# site renders its router config; after heal both sites' router configs hold
# both orgs' stanzas, the same stanzas at both sites.
#
# Driven by: the portal's own acl.Render (ops/goat-zenoh-portal/internal/acl),
# fed by the registry's ApprovedVendorPrefixes, as renderACL calls it on an org
# approval (internal/api/handlers.go), through the harness's portal helper
# (reg_render in ../admin-stores.sh); the approvals are SQL in the shape of
# CreateVendor then ApproveVendor (reg_org). After heal each site runs the
# portal's periodic render (api.KeepACLRendered, which cmd/portal/main.go
# starts at boot; reg_rerender), which brings in the org approved at the other
# site. The stanzas are compared as a set of lines, since each site inserts
# them in the order it learned of the orgs.

ORG_A="ha$(xid | cut -c1-8)"
ORG_B="hb$(xid | cut -c1-8)"
EXPECT=""

seed() { reg_render a "$SCRATCH/router-a"; reg_render b "$SCRATCH/router-b"; }
write_a() { reg_org a "$ORG_A"; reg_render a "$SCRATCH/router-a"; }
write_b() { reg_org b "$ORG_B"; reg_render b "$SCRATCH/router-b"; }

check() {
  local s org
  for s in a b; do reg_rerender "$s" "$SCRATCH/router-$s"; done
  for s in a b; do
    for org in "$ORG_A" "$ORG_B"; do
      expect_eq "$s: router config rules for $org" "$(grep -c "id: \"trial-peer-w-$org\"" "$SCRATCH/router-$s/config.json5")" 1
    done
  done
  expect_eq "router config stanzas equal at both sites" \
    "$(cmp -s <(LC_ALL=C sort "$SCRATCH/router-a/config.json5") <(LC_ALL=C sort "$SCRATCH/router-b/config.json5") && echo yes || echo no)" yes
}
