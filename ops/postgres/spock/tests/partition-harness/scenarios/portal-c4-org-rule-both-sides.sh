# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row P51. Class 4: unique by value.
# Pass beyond the common conditions (inventory §10, "One queue entry"): while
# cut off, each site registers a pod of one org, which writes that org's org
# rule; after heal both rules are at both sites and the org is one entry in
# the resolution queue at each site.
#
# Driven by: SQL in the shape of the registry's RegisterCarriagePod
# (ops/goat-zenoh-portal/internal/registry/carriage.go), the write behind
# POST /api/carriage/pods for an org with no live org rule: one carriage_rules
# row of kind org, active at once. One live org rule per org is a partial
# unique index (carriage_rules_one_org_rule); the design (§5.3) keeps it per
# site, as probation's holds (schema version 9), and value_collisions lists an
# org with more than one live org rule for the operator to archive all but
# one. Each site names itself first (reg_sites), as a portal given GOAT_SITE
# does.

ORG="ho$(xid | cut -c1-8)"
EXPECT=""

seed() { reg_sites; }
org_rule() { # org_rule <site>
  reg "$1" "INSERT INTO carriage_rules (id, kind, source_org, pod_org, reason, granted_by, accepted_by, state, created_at, updated_at)
            VALUES ('cr_$(xid | cut -c1-16)', 'org', '$ORG', '$ORG', 'org rule made at $1', '$ORG', '$ORG', 'active',
                    $(now_s), $(now_s));"
}
write_a() { org_rule a; }
write_b() { org_rule b; }

check() {
  local s
  for s in a b; do
    expect_eq "$s: live org rules for $ORG" \
      "$(reg "$s" "SELECT string_agg(reason, ',' ORDER BY reason) FROM carriage_rules
                   WHERE kind = 'org' AND source_org = '$ORG' AND state <> 'archived';")" \
      "org rule made at a,org rule made at b"
    expect_eq "$s: queue entries for $ORG" "$(queue_entries "$s" portal_registry carriage_rules "$ORG")" 1
  done
}
