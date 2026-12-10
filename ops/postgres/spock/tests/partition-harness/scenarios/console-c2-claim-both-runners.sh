# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Rows C7, C8, C18. Class 2: changes to an owned record.
# Pass beyond the common conditions (inventory §10): one runner claims the
# proposal both sites hold; one setup key and one identity are minted for it.
# A claim of that proposal asked at B, the site that does not own it, is
# refused there (409 not_owner).
#
# Driven by: the real console and the real onboard-runner (../admin-stores.sh).
# Before the cut, A's console admits one person (intake, sponsor approval,
# approval), so both sites hold that proposal as approved. While cut off, each
# site admits a person of its own, and each site's runner runs one cycle
# against its own console: it claims every approved proposal it sees and
# mints for it at its own site.
#
# Passes with the owner-filtered claim (design §3.1, class 2): the shared
# proposal is owned by A, the site that admitted it, so only A's runner can
# claim it. Without the filter the claim is a status compare-and-set that each
# site's runner wins on its own copy, and the shared person gets two setup
# keys and two identities (inventory C7).

SHARED="c2-shared-$RUN"
OWN_A="c2-own-a-$RUN"
OWN_B="c2-own-b-$RUN"
EXPECT=""

seed() { con_admit a "$SHARED" "$SHARED@example.org" > "$SCRATCH/shared.id"; }
write_a() { con_admit a "$OWN_A" "$OWN_A@example.org" > /dev/null; runner_cycle a; }
write_b() {
  con_status b POST "/api/onboard/proposals/$(cat "$SCRATCH/shared.id")/claim" '{}' > "$SCRATCH/b.claim"
  con_admit b "$OWN_B" "$OWN_B@example.org" > /dev/null
  runner_cycle b
}

check() {
  local s h id claimers=0
  id="$(cat "$SCRATCH/shared.id")"
  for s in a b; do
    grep -E 'msg=(claimed|minted)|level=ERROR' "$SCRATCH/runner-$s.log" | sed "s/^/      [runner $s] /" || true
    if grep 'msg=claimed' "$SCRATCH/runner-$s.log" | grep -q "id=$id"; then claimers=$((claimers + 1)); fi
  done
  expect_eq "runners that claimed $SHARED" "$claimers" 1
  expect_eq "b: a claim of $SHARED asked off the owner site" "$(cat "$SCRATCH/b.claim")" "409 not_owner"
  for h in "$SHARED" "$OWN_A" "$OWN_B"; do
    for s in a b; do
      expect_eq "$s: setup keys named $h" "$(nb "$s" "SELECT count(*) FROM setup_keys WHERE name = '$h';")" 1
      expect_eq "$s: identities for $h@example.org" \
        "$(kr "$s" "SELECT count(*) FROM identities WHERE traits->>'email' = '$h@example.org';")" 1
    done
  done
  for s in a b; do
    expect_eq "$s: $SHARED's proposal" "$(cdb "$s" "SELECT status FROM onboard_proposals WHERE id = '$id';")" onboarded
  done
}
