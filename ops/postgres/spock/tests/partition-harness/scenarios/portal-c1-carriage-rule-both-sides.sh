# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Rows P50, P54, P56. Class 1: new rows with site-unique ids.
# Pass beyond the common conditions (inventory §10, "Two rule rows"): while cut
# off, each site makes a named carriage rule for one source org, and after heal
# both rules are at both sites.
#
# Driven by: SQL in the shape of the registry's CreateCarriageRule
# (ops/goat-zenoh-portal/internal/registry/carriage.go), the write behind
# POST /api/carriage/rules: one carriage_rules row whose id is "cr_" and 16
# random hex digits, so two sites never pick the same id. A reactivation (P54)
# and a ratified exclusion (P56) insert the same shape of row.

ORG="hc$(xid | cut -c1-8)"
EXPECT=""

rule() { # rule <site>
  reg "$1" "INSERT INTO carriage_rules (id, kind, source_org, pod_org, until, reason, granted_by, state, created_at, updated_at)
            VALUES ('cr_$(xid | cut -c1-16)', 'named', '$ORG', 'pod-org', $(( $(now_s) + 86400 )), 'made at $1',
                    'custodian-$1', 'proposed', $(now_s), $(now_s));"
}
write_a() { rule a; }
write_b() { rule b; }

check() {
  local s
  for s in a b; do
    expect_eq "$s: carriage rules for $ORG" \
      "$(reg "$s" "SELECT string_agg(reason, ',' ORDER BY reason) FROM carriage_rules WHERE source_org = '$ORG';")" \
      "made at a,made at b"
  done
}
