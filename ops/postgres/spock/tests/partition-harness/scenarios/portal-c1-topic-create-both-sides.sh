# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row P19. Class 1: new rows with site-unique or derived ids.
# Pass beyond the common conditions (inventory §10, "One topics row"): while
# cut off, each site registers the same topic for one org, neither site
# refuses it, and after heal both sites hold one row for it under one id.
#
# Driven by: SQL in CreateTopic's shape (reg_topic in ../admin-stores.sh), the
# write behind `POST /api/orgs/{vendor}/topics`. Before the cut the org and two
# topics are registered at A, as on any goatnet with a catalogue. They reach B
# by replication, which does not move B's sequence for topics.id.
#
# Fails today, as design §3.1 says for class 1: topics.id is a per-site
# integer sequence, so B's first topic takes an id A has already used.

ORG="h$(xid | cut -c1-8)"
TOPIC="$ORG/harness/new/v1"
EXPECT=""

seed() {
  reg_org a "$ORG"
  reg_topic a "$ORG" "$ORG/harness/first/v1" > /dev/null
  reg_topic a "$ORG" "$ORG/harness/second/v1" > /dev/null
}
write_a() { reg_topic a "$ORG" "$TOPIC" > "$SCRATCH/a"; }
write_b() { reg_topic b "$ORG" "$TOPIC" > "$SCRATCH/b"; }

check() {
  local s
  for s in a b; do
    expect_eq "$s: registering $TOPIC while cut off" "$(grep -q '^refused' "$SCRATCH/$s" && cat "$SCRATCH/$s" || echo accepted)" accepted
  done
  for s in a b; do
    expect_eq "$s: rows for $TOPIC" "$(reg "$s" "SELECT count(*) FROM topics WHERE vendor_prefix = '$ORG' AND key_pattern = '$TOPIC';")" 1
  done
  expect_eq "the id of $TOPIC at B" \
    "$(reg b "SELECT coalesce(string_agg(id::text, ','), '') FROM topics WHERE vendor_prefix = '$ORG' AND key_pattern = '$TOPIC';")" \
    "$(reg a "SELECT coalesce(string_agg(id::text, ','), '') FROM topics WHERE vendor_prefix = '$ORG' AND key_pattern = '$TOPIC';")"
}
