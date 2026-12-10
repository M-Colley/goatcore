# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Design §5.2 (the check at Spock's apply): a re-stamp of a slot's enrolment
# record is captured only at the hub, so a portal_slot_restamps row that
# arrives from another site is not applied. Site A is the hub; idx 2 is B's
# and B enrols a machine on it before the cut.
#
# Cut off: B writes a re-stamp row for its own slot directly, outside
# portal_restamp_slot (which refuses it away from the hub). Applied elsewhere,
# it would make a later owner enrolment of that assignment refused everywhere
# (GP004). After heal, A has no such row
# and logs the refusal with B as the sending node. B then deletes its row
# locally (spock.repair_mode, the repair a site makes of its own record), and
# the hub's own re-stamp reaches B and overrides B's record there.
#
# Driven by: SQL, through portal_enrol_slot and portal_restamp_slot
# (reg_enrol, reg_restamp in ../admin-stores.sh); B's write is a direct INSERT.

SB="c2r-b-$RUN"
EXPECT=""

slot2() { reg_slot_at "$1" 2; }
restamps() { # restamps <site>  -> portal_slot_restamps rows for B's slot
  reg "$1" "SELECT count(*) FROM portal_slot_restamps WHERE slot_id = '$(slot2 "$1")';"
}
refusals() { # refusals <site> <sender> <reason>
  [[ "$(reg "$1" "SELECT to_regclass('portal_apply_refused') IS NOT NULL;")" == t ]] || { echo "no portal_apply_refused table"; return; }
  reg "$1" "SELECT count(*) FROM portal_apply_refused
             WHERE tbl = 'portal_slot_restamps' AND key = '$(slot2 "$1")' AND sender = '$2' AND reason = '$3';"
}

seed() {
  reg_sites
  reg_hub_pool 4
  reg_ranges a:0-1 b:2-3
  sync_all
  reg_claim_idx b "$SB" > "$SCRATCH/claim"
  reg_enrol b "$(slot2 b)" owner-custodian > "$SCRATCH/enrol"
  sync_all
}
write_a() { :; }
write_b() {
  reg b "INSERT INTO portal_slot_restamps (slot_id, assignment_id, enrolled_by, node_class, made_by, made_site)
           SELECT slot_id, assignment_id, 'rogue-custodian', 'ROGUE', 'rogue', 'site_b' FROM slots WHERE slot_id = '$(slot2 b)';" >/dev/null
}
after_heal() {
  restamps a > "$SCRATCH/a-restamps"
  refusals a site_b not_hub > "$SCRATCH/a-refused"
  # B repairs its own record without replicating the repair.
  reg b "BEGIN; SELECT spock.repair_mode(true);
         DELETE FROM portal_slot_restamps WHERE slot_id = '$(slot2 b)' AND made_by = 'rogue';
         SELECT spock.repair_mode(false); COMMIT;" >/dev/null
  # The hub's own re-stamp reaches B.
  reg_restamp a "$(slot2 a)" hub-custodian > "$SCRATCH/restamp"
}
check() {
  local s
  expect_eq "b: B claimed idx" "$(cat "$SCRATCH/claim")" 2
  expect_eq "b: B enrols a machine on its own slot" "$(cat "$SCRATCH/enrol")" enrolled
  expect_eq "a: re-stamp rows for B's slot when B's row arrives" "$(cat "$SCRATCH/a-restamps")" 0
  expect_eq "a: refusals logged for the re-stamp from site_b" "$(cat "$SCRATCH/a-refused")" 1
  expect_eq "a: the hub re-stamps B's slot" "$(cat "$SCRATCH/restamp")" restamped
  for s in a b; do
    expect_eq "$s: re-stamp rows for B's slot" "$(restamps "$s")" 1
    expect_eq "$s: the slot's record after the hub's re-stamp" \
      "$(reg "$s" "SELECT coalesce(enrolled_by, '') || '/' || coalesce(node_class, '') FROM slots WHERE slot_id = '$(slot2 "$s")';")" \
      "hub-custodian/SENSOR"
  done
}
