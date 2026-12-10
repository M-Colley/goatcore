# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Design §5.2 (the check at Spock's apply): a slot's enrolment record that
# arrives from a site that does not own the slot is not applied. Site A, the
# hub, owns idx 0 and enrols a machine on it before the cut.
#
# Cut off: B writes the record of A's slot with its own guards disabled, so
# only the check at apply stands between that write and A. After heal, A keeps its own record, applies the rest
# of B's change, and logs the refusal in portal_apply_refused with B as the
# sending node. Then B's subscription from A forwards origins, and A enrols the
# slot again: B cannot tell the node that made a forwarded commit, so it keeps
# its record and logs the refusal (reason forwarding). Forwarding is put back,
# and the owner's next enrolment reaches both sites.
#
# Then, in one transaction with its guards disabled, B moves its own slot at
# idx 3 to idx 100 and A's slot to idx 3, and writes A's slot's record; and in
# another it deletes A's slot at idx 1 and inserts it again with a record. A
# applies neither: its slots keep their index and their record, the removal
# and the new row are skipped, and each refusal is logged. B then repairs its
# own rows from A's (spock.repair_mode), so the sites agree again.
#
# Driven by: SQL. The owner's writes go through portal_enrol_slot (reg_enrol in
# ../admin-stores.sh); B's write is a direct UPDATE with its triggers disabled.

SA="c2n-a-$RUN"
# B's re-insert of A's idx 1 slot meets the row A kept (A skipped the removal):
# Spock applies it as an update, whose record A keeps.
EXPECT="a portal_registry resolution slots insert_exists:apply_remote 1"

slot0() { reg_slot_at "$1" 0; }
record_of() { # record_of <site>  -> enrolled_by/node_class of A's slot
  reg "$1" "SELECT coalesce(enrolled_by, '') || '/' || coalesce(node_class, '') FROM slots WHERE slot_id = '$(slot0 "$1")';"
}
slot_row() { # slot_row <site> <slot_id>  -> the row as JSON
  reg "$1" "SELECT to_jsonb(s)::text FROM slots s WHERE slot_id = '$2';"
}
refusals() { # refusals <site> <sender> <reason>  -> matching portal_apply_refused rows for A's slot
  [[ "$(reg "$1" "SELECT to_regclass('portal_apply_refused') IS NOT NULL;")" == t ]] || { echo "no portal_apply_refused table"; return; }
  reg "$1" "SELECT count(*) FROM portal_apply_refused
             WHERE tbl = 'slots' AND key = '$(slot0 "$1")' AND sender = '$2' AND reason = '$3';"
}
guards() { # guards <site> <DISABLE|ENABLE>   the store's own triggers on slots
  reg "$1" "DO \$\$ DECLARE t text; BEGIN
              FOREACH t IN ARRAY ARRAY['slots_enrolment_refuse', 'slots_owner_refuse'] LOOP
                IF EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = t) THEN
                  EXECUTE format('ALTER TABLE slots $2 TRIGGER %I', t);
                END IF;
              END LOOP;
            END \$\$;" >/dev/null
}

seed() {
  reg_sites
  reg_hub_pool 4
  reg_ranges a:0-1 b:2-3
  sync_all
  reg_claim_idx a "$SA" > "$SCRATCH/claim"
  reg_enrol a "$(slot0 a)" owner-custodian > "$SCRATCH/enrol"
  sync_all
}
write_a() { :; }
write_b() {
  guards b DISABLE
  reg b "UPDATE slots SET enrolled_by = 'rogue-custodian', node_class = 'ROGUE', generation = generation + 1
          WHERE slot_id = '$(slot0 b)';" >/dev/null
  guards b ENABLE
}
after_heal() {
  record_of a > "$SCRATCH/a-record"
  refusals a site_b not_owner > "$SCRATCH/a-refused"
  reg a "SELECT generation FROM slots WHERE slot_id = '$(slot0 a)';" > "$SCRATCH/a-gen"
  reg b "SELECT generation FROM slots WHERE slot_id = '$(slot0 b)';" > "$SCRATCH/b-gen"
  # B forwards origins from A; the owner's next enrolment arrives at B refused.
  reg b "UPDATE spock.subscription SET sub_forward_origins = '{all}' WHERE sub_name = 'sub_a_to_b';" >/dev/null
  reg_enrol a "$(slot0 a)" owner-second > "$SCRATCH/enrol2"
  sync_all
  record_of b > "$SCRATCH/b-record-forwarding"
  refusals b site_a forwarding > "$SCRATCH/b-refused-forwarding"
  reg b "UPDATE spock.subscription SET sub_forward_origins = '{}' WHERE sub_name = 'sub_a_to_b';" >/dev/null
  sync_all
  # The owner's remedy: the record written again.
  reg_enrol a "$(slot0 a)" owner-third > "$SCRATCH/enrol3"
  sync_all
  local s0 s1 s3 r0 r1 r3 n0
  s0=$(slot0 a); s1=$(reg_slot_at a 1); s3=$(reg_slot_at a 3)
  r0=$(slot_row a "$s0"); r1=$(slot_row a "$s1"); r3=$(slot_row a "$s3")
  n0=$(reg a "SELECT count(*) FROM portal_apply_refused WHERE tbl = 'slots' AND key = '$s0';")
  # B moves A's slot into its own range and writes its record.
  guards b DISABLE
  reg b "BEGIN;
         UPDATE slots SET idx = 100 WHERE slot_id = '$s3';
         UPDATE slots SET idx = 3 WHERE slot_id = '$s0';
         UPDATE slots SET enrolled_by = 'rogue-moved', node_class = 'ROGUE' WHERE slot_id = '$s0';
         COMMIT;" >/dev/null
  # B removes A's slot at idx 1 and inserts it again with a record.
  reg b "BEGIN;
         CREATE TEMP TABLE c2n_copy ON COMMIT DROP AS SELECT * FROM slots WHERE slot_id = '$s1';
         DELETE FROM slots WHERE slot_id = '$s1';
         UPDATE c2n_copy SET enrolled_by = 'rogue-reinsert', node_class = 'ROGUE';
         INSERT INTO slots SELECT * FROM c2n_copy;
         COMMIT;" >/dev/null
  guards b ENABLE
  sync_all
  reg a "SELECT idx || '/' || coalesce(enrolled_by, '') FROM slots WHERE slot_id = '$s0';" > "$SCRATCH/a-moved"
  reg a "SELECT idx FROM slots WHERE slot_id = '$s3';" > "$SCRATCH/a-idx3"
  reg a "SELECT count(*) || '/' || coalesce(max(enrolled_by), '') FROM slots WHERE slot_id = '$s1';" > "$SCRATCH/a-reinsert"
  reg a "SELECT count(*) FILTER (WHERE key = '$s0') - $n0 || '/' || count(*) FILTER (WHERE key = '$s3')
                 || '/' || (count(*) FILTER (WHERE key = '$s1') > 0)
           FROM portal_apply_refused WHERE tbl = 'slots' AND sender = 'site_b' AND reason = 'not_owner';" > "$SCRATCH/a-refused-moves"
  # B repairs its own rows from A's, without replicating the repair.
  guards b DISABLE
  reg b "BEGIN; SELECT spock.repair_mode(true);
         DELETE FROM slots WHERE slot_id IN ('$s0', '$s1', '$s3');
         INSERT INTO slots SELECT * FROM jsonb_populate_record(NULL::slots, \$j\$$r0\$j\$::jsonb);
         INSERT INTO slots SELECT * FROM jsonb_populate_record(NULL::slots, \$j\$$r1\$j\$::jsonb);
         INSERT INTO slots SELECT * FROM jsonb_populate_record(NULL::slots, \$j\$$r3\$j\$::jsonb);
         SELECT spock.repair_mode(false); COMMIT;" >/dev/null
  guards b ENABLE
}
check() {
  local s
  expect_eq "a: A claimed idx" "$(cat "$SCRATCH/claim")" 0
  expect_eq "a: A enrols a machine on its own slot" "$(cat "$SCRATCH/enrol")" enrolled
  expect_eq "a: A's record when B's write arrives" "$(cat "$SCRATCH/a-record")" "owner-custodian/SENSOR"
  expect_eq "a: refusals logged for the slot from site_b" "$(cat "$SCRATCH/a-refused")" 1
  expect_eq "a: the rest of B's change is applied (generation)" "$(cat "$SCRATCH/a-gen")" "$(cat "$SCRATCH/b-gen")"
  expect_eq "a: the owner enrols again" "$(cat "$SCRATCH/enrol2")" enrolled
  expect_eq "b: B's record when the owner's enrolment arrives while B forwards origins" \
    "$(cat "$SCRATCH/b-record-forwarding")" "rogue-custodian/ROGUE"
  expect_eq "b: refusals logged for the slot from site_a while B forwards origins" \
    "$(cat "$SCRATCH/b-refused-forwarding")" 1
  expect_eq "a: the owner's third enrolment" "$(cat "$SCRATCH/enrol3")" enrolled
  expect_eq "a: A's slot when B moves it to idx 3 and writes its record" "$(cat "$SCRATCH/a-moved")" "0/owner-third"
  expect_eq "a: B's slot when B moves it to idx 100" "$(cat "$SCRATCH/a-idx3")" 3
  expect_eq "a: A's slot at idx 1 when B deletes it and inserts it with a record" "$(cat "$SCRATCH/a-reinsert")" "1/"
  expect_eq "a: refusals logged (A's slot moved and written / B's slot moved / A's idx 1 replaced)" \
    "$(cat "$SCRATCH/a-refused-moves")" "2/1/true"
  for s in a b; do
    expect_eq "$s: the slot's record after the owner's third enrolment" "$(record_of "$s")" "owner-third/SENSOR"
    expect_eq "$s: forward_origins of $s's subscription" \
      "$(reg "$s" "SELECT coalesce(cardinality(sub_forward_origins), 0) FROM spock.subscription;")" 0
  done
}
