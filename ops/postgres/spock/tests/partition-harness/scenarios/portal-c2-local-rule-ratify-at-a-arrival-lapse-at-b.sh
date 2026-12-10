# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row P60. Class 2: changes to an owned record.
# Pass beyond the common conditions (inventory §10, "The lapse on arrival away
# from the owner is refused; one decision, the owner's, at both sites"): a pod on slot idx 0, in A's range, sends the same ledger line to
# A and to B while they are cut off. A records it and ratifies it. B records it
# and, from its own state (the line's authority is not one it knows, or a
# revocation it holds covers the line), lets it lapse on arrival. B does not
# own the pod's slot, so its lapse is refused and the line stays pending at B
# with B's reason. After heal the line has one decision, A's ratify, at both
# sites.
#
# Driven by: SQL in the shape of the registry's RecordLocalRule
# (ops/goat-zenoh-portal/internal/registry/carriage.go), the write behind
# POST /api/carriage/pods/{pod_slot}/ledger, and of DecideLocalRule through
# portal_decide_local_rule (POST /api/carriage/local-rules/{id}/ratify). The
# arrival lapse is the insert into carriage_local_rule_decisions that
# RecordLocalRule makes; from schema version 20 the store refuses it away from
# the pod slot's owner site, and RecordLocalRule writes it only there, keeping
# the reason in arrival_note. A store without arrival_note records the line
# without it.

SA="c2la-a-$RUN"
EXPECT="a portal_registry resolution carriage_local_rules insert_exists:apply_remote 1
b portal_registry resolution carriage_local_rules insert_exists:keep_local 1"

seed() {
  reg_sites
  reg_hub_pool 4
  reg_ranges a:0-1 b:2-3
  sync_all
  reg_claim_idx a "$SA" > "$SCRATCH/claim"
  sync_all
}
pod() { reg_slot_at "$1" 0; }
line() { # line <site> [note]  RecordLocalRule's insert; the note goes in arrival_note where the store has it
  local cols="" vals=""
  if [[ -n "${2:-}" && "$(reg "$1" "SELECT count(*) FROM information_schema.columns
                                     WHERE table_name = 'carriage_local_rules' AND column_name = 'arrival_note';")" == 1 ]]; then
    cols=", arrival_note" vals=", '$2'"
  fi
  reg "$1" "INSERT INTO carriage_local_rules (pod_slot, seq, entry, action, source_slot, until, reason,
              authority_identity, entry_ts, received_at$cols)
            VALUES ('$(pod "$1")', 1, '{\"seq\":1,\"action\":\"allow\"}', 'allow', 'src-$SA', $(( $(now_s) + 86400 )),
              'partition harness', 'pod-authority', $(now_s), $(now_s)$vals)
            RETURNING id;"
}
write_a() {
  local id; id="$(line a)"
  reg_do a decided "SELECT portal_decide_local_rule('$id', 'ratified', 'partition harness', 'site_a', 'cr_ratified', $(now_s));" \
    > "$SCRATCH/a"
}
write_b() {
  local id; id="$(line b "the line's authority is not a named local authority of this pod")"
  reg_do b lapsed "INSERT INTO carriage_local_rule_decisions (local_rule_id, state, note, decided_at, decided_by)
                   VALUES ('$id', 'lapsed', 'not a named local authority', $(now_s), 'portal');" > "$SCRATCH/b"
}

check() {
  local s
  expect_eq "a: A claimed idx" "$(cat "$SCRATCH/claim")" 0
  expect_eq "a: A ratifies its pod's line" "$(cat "$SCRATCH/a")" decided
  expect_eq "b: B's arrival lapse of A's pod's line" "$(sed 's/^refused:.*/refused/' "$SCRATCH/b")" refused
  for s in a b; do
    expect_eq "$s: the line's decisions" \
      "$(reg "$s" "SELECT coalesce(string_agg(d.state || '/' || d.decided_by || '/' || coalesce(d.ratified_rule_id, ''), ','), '')
                     FROM carriage_local_rule_decisions d JOIN carriage_local_rules l ON l.id = d.local_rule_id
                    WHERE l.pod_slot = '$(pod "$s")' AND l.seq = 1;")" \
      "ratified/site_a/cr_ratified"
  done
}
