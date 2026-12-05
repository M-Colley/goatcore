# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row P53. Class 3: a revocation (design §3.1, ledger kind portal.carriage_rule).
# Pass beyond the common conditions (inventory §10, "Revoked once in effect"):
# B made an active carriage rule. While cut off, A revokes it and B, its owner,
# extends it; after heal the rule is revoked at both sites, B's new end date is
# kept, and each site's ledger holds the one revocation.
#
# Driven by: SQL in the shape of the registry's RevokeCarriageRule and
# ExtendCarriageRule (ops/goat-zenoh-portal/internal/registry/carriage.go),
# the writes behind POST /api/carriage/rules/{id}/revoke and .../extend. The
# design (§5.3) makes a revoke a goat_revocations row of kind
# portal.carriage_rule, read through carriage_rules_effective, as grants and
# grants_effective; a store without that view archives the row, as the portal
# does today, and B's later extend of the same row replaces it.

RULE="cr_$(xid | cut -c1-16)"
EXPECT=""

seed() {
  reg_sites
  reg b "INSERT INTO carriage_rules (id, kind, source_org, pod_org, until, reason, granted_by, accepted_by, state, created_at, updated_at)
         VALUES ('$RULE', 'named', 'src-org', 'pod-org', 4102444800, 'made at b', 'custodian-b', 'pod-custodian', 'active',
                 $(now_s), $(now_s));" >/dev/null
  sync_all
}
effective() { # effective <site>  -> the state the portal reads for the rule
  if [[ "$(reg "$1" "SELECT to_regclass('carriage_rules_effective') IS NOT NULL;")" == t ]]; then
    reg "$1" "SELECT state || '/' || coalesce(archive_reason, '') || '/' || until FROM carriage_rules_effective WHERE id = '$RULE';"
  else
    reg "$1" "SELECT state || '/' || coalesce(archive_reason, '') || '/' || until FROM carriage_rules WHERE id = '$RULE';"
  fi
}
write_a() {
  if [[ "$(reg a "SELECT to_regclass('carriage_rules_effective') IS NOT NULL;")" == t ]]; then
    reg a "SELECT goat_revoke('portal.carriage_rule', '$RULE', 'site_a');" > /dev/null
  else
    reg a "UPDATE carriage_rules SET state = 'archived', archived_at = $(now_s), archive_reason = 'revoked',
                  archived_by = 'custodian-a', updated_at = $(now_s) WHERE id = '$RULE' AND state <> 'archived';"
  fi
}
write_b() {
  sleep 1
  reg b "UPDATE carriage_rules SET until = 4102531200, updated_at = $(now_s) WHERE id = '$RULE' AND state <> 'archived';"
}

check() {
  local s
  for s in a b; do
    expect_eq "$s: rule $RULE in effect" "$(effective "$s")" "archived/revoked/4102531200"
    expect_eq "$s: ledger rows for $RULE" "$(reg_ledger "$s" portal.carriage_rule "$RULE")" 1
  done
}
