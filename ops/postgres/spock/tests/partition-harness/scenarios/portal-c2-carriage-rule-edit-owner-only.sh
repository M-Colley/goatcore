# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Rows P52, P57. Class 2: changes to an owned record.
# Pass beyond the common conditions (inventory §10, "The non-owner edit is
# refused"): A made a proposed carriage rule, and an org's source slot in A's
# range is opted out of its org rule. While cut off, A accepts the rule and B
# extends it and opts the source back in. B's two writes are refused; after heal
# the rule is A's accepted rule with its first end date at both sites, and the
# source is still opted out at both.
#
# Driven by: SQL in the shape of the registry's AcceptCarriageRule and
# ExtendCarriageRule (ops/goat-zenoh-portal/internal/registry/carriage.go),
# the writes behind POST /api/carriage/rules/{id}/accept and .../extend, and
# SetCarriageOptOut, behind PUT /api/carriage/sources/{slot}/org-rule. The
# design (§5.3) makes the site that made a rule its owner (owner_site), and
# the site that owns a source slot the owner of its opt-out; another site's
# write is refused (GP001). Opting back in sets opted_in_at instead of deleting
# the row, so the opt-out and the opt-in are one row; a store without that
# column deletes the row, as the portal does today.

RULE="cr_$(xid | cut -c1-16)"
SYS="hq$(xid | cut -c1-8)"
EXPECT=""

seed() {
  reg_sites
  reg_hub_pool 2
  reg_ranges a:0-0 b:1-1
  reg_claim_idx a "$SYS" > "$SCRATCH/claim"
  reg a "INSERT INTO carriage_rules (id, kind, source_slot, pod_org, until, reason, granted_by, state, created_at, updated_at)
         VALUES ('$RULE', 'named', '$(reg_slot_at a 0)', 'pod-org', 4102444800, 'made at a', 'custodian-a', 'proposed',
                 $(now_s), $(now_s));
         INSERT INTO carriage_opt_outs (source_slot, opted_out_by, opted_out_at) VALUES ('$(reg_slot_at a 0)', 'custodian-a', $(now_s));" >/dev/null
  sync_all
}
write_a() {
  reg_do a accepted "UPDATE carriage_rules SET state = 'active', accepted_by = 'pod-custodian', updated_at = $(now_s)
                     WHERE id = '$RULE' AND state = 'proposed';" > "$SCRATCH/a"
}
write_b() {
  local slot; slot="$(reg_slot_at b 0)"
  sleep 1
  reg_do b extended "UPDATE carriage_rules SET until = 4102531200, updated_at = $(now_s)
                     WHERE id = '$RULE' AND state <> 'archived';" > "$SCRATCH/b-extend"
  if [[ "$(reg b "SELECT count(*) FROM information_schema.columns WHERE table_name = 'carriage_opt_outs' AND column_name = 'opted_in_at';")" == 1 ]]; then
    reg_do b opted-in "UPDATE carriage_opt_outs SET opted_in_at = $(now_s), opted_in_by = 'custodian-b' WHERE source_slot = '$slot';" > "$SCRATCH/b-optin"
  else
    reg_do b opted-in "DELETE FROM carriage_opt_outs WHERE source_slot = '$slot';" > "$SCRATCH/b-optin"
  fi
}

check() {
  local s slot
  expect_eq "a: A claimed idx" "$(cat "$SCRATCH/claim")" 0
  expect_eq "a: A accepts its rule" "$(cat "$SCRATCH/a")" accepted
  expect_eq "b: B extends A's rule" "$(sed 's/^refused:.*/refused/' "$SCRATCH/b-extend")" refused
  expect_eq "b: B opts A's source back in" "$(sed 's/^refused:.*/refused/' "$SCRATCH/b-optin")" refused
  for s in a b; do
    slot="$(reg_slot_at "$s" 0)"
    expect_eq "$s: rule $RULE" \
      "$(reg "$s" "SELECT state || '/' || coalesce(accepted_by, '') || '/' || until FROM carriage_rules WHERE id = '$RULE';")" \
      "active/pod-custodian/4102444800"
    expect_eq "$s: source opted out" \
      "$(reg "$s" "SELECT count(*) FROM carriage_opt_outs WHERE source_slot = '$slot'
                   $( [[ "$(reg "$s" "SELECT count(*) FROM information_schema.columns WHERE table_name = 'carriage_opt_outs' AND column_name = 'opted_in_at';")" == 1 ]] && echo "AND opted_in_at IS NULL");")" 1
  done
}
