# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row P60. Class 2: changes to an owned record.
# Pass beyond the common conditions (inventory §10, "The non-owner decision is
# refused"): a pod on slot idx 2, in B's range, sent B a ledger line before the
# cut. While cut off, the hub (A) is asked to ratify the line and B, the pod's
# owner site, lets it lapse. A's decision is refused; after heal B's decision
# is the line's state at both sites.
#
# Driven by: SQL, through the registry's own portal_decide_local_rule, the
# write behind DecideLocalRule (POST /api/carriage/local-rules/{id}/ratify and
# …/lapse). Design §5.3: a decision is an insert-only row unique on the line,
# written at the pod's owner site (portal_slot_owner of the pod's slot).

SB="c2lr-b-$RUN"
EXPECT=""

seed() {
  reg_sites
  reg_hub_pool 4
  reg_ranges a:0-1 b:2-3
  sync_all
  reg_claim_idx b "$SB" > "$SCRATCH/claim"
  reg_do b recorded "INSERT INTO carriage_local_rules (pod_slot, seq, entry, action, source_slot, until, reason,
                       authority_identity, entry_ts, received_at)
                     VALUES ('$(reg_slot_at b 2)', 1, '{\"seq\":1,\"action\":\"allow\"}', 'allow', 'src-$SB',
                       $(( $(now_s) + 86400 )), 'partition harness', 'pod-authority', $(now_s), $(now_s));" \
    > "$SCRATCH/line"
  sync_all
}
rule_id() { reg "$1" "SELECT coalesce(min(id), '') FROM carriage_local_rules WHERE pod_slot = '$(reg_slot_at "$1" 2)' AND seq = 1;"; }
decide() { # decide <site> <ratified|lapsed>  -> decided | refused: ...
  reg_do "$1" decided "SELECT portal_decide_local_rule('$(rule_id "$1")', '$2', 'partition harness', 'site_$1', '', $(now_s));"
}
write_a() { decide a ratified > "$SCRATCH/a"; }
write_b() { decide b lapsed > "$SCRATCH/b"; }

check() {
  local s
  expect_eq "b: B claimed idx" "$(cat "$SCRATCH/claim")" 2
  expect_eq "b: the pod's line recorded at B" "$(cat "$SCRATCH/line")" recorded
  expect_eq "a: the hub ratifies the line of B's pod" "$(sed 's/^refused:.*/refused/' "$SCRATCH/a")" refused
  expect_eq "b: B lets its pod's line lapse" "$(cat "$SCRATCH/b")" decided
  for s in a b; do
    expect_eq "$s: the line's decision" \
      "$(reg "$s" "SELECT coalesce(string_agg(state || '/' || coalesce(decided_by, ''), ','), '')
                     FROM carriage_local_rules_effective WHERE pod_slot = '$(reg_slot_at "$s" 2)' AND seq = 1;")" \
      "lapsed/site_b"
  done
}
