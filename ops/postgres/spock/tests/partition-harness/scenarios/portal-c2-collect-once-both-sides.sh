# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row P7. Class 2: changes to an owned record.
# Pass beyond the common conditions (inventory §10, "One collection; the second
# site refuses"): a person onboarded at A asks for their fabric credential at
# both sites while cut off; A hands it out, B refuses, and after heal the slot
# shows one collection, A's, at both sites.
#
# Driven by: SQL in the shape of collectFabricCredential
# (ops/goat-zenoh-portal/internal/api/collect.go): it reads collected_at and
# cert_minted_at, refuses when either is set, then writes the key hash
# (UpdateVendorAPIKey), the cert stamp (StampSlotCertAt) and collected_at
# (StampSlotCollectedAt). Before the cut A claims the slot (reg_claim), stamps
# the person's identity on it and registers its org row, as onboarding does.
# The design adds slots.owner_site and refuses a collection off the owner
# before anything is written (reg_owned in ../admin-stores.sh).
#
# The scenario drives SQL in the store's shape with the design's filter: once
# slots has owner_site, B's collection is refused whether or not the
# portal's own handler filters. The portal's handler is not exercised; gate
# row I1 moves this scenario to the portal API.

SYS="hp$(xid | cut -c1-8)"
IDENTITY="$(python3 -c 'import uuid; print(uuid.uuid4())')"
EXPECT=""

seed() {
  reg_pool 2
  ANCHOR="$(reg_claim a "$SYS")"
  reg a "UPDATE slots SET identity_id = '$IDENTITY' WHERE slot_id = '$ANCHOR';"
  reg_org a "$ANCHOR"
}
collect() { # collect <site>  -> "collected", or "refused: <reason>"
  local anchor state
  anchor="$(reg "$1" "SELECT slot_id FROM slots WHERE identity_id = '$IDENTITY' AND revoked_at IS NULL;")"
  state="$(reg "$1" "SELECT (collected_at IS NOT NULL)::text || (cert_minted_at IS NOT NULL)::text
                     FROM slots WHERE slot_id = '$anchor';")"
  case "$state" in
    true*) echo "refused: already_collected"; return 0 ;;
    falsetrue) echo "refused: already_minted"; return 0 ;;
  esac
  # The design refuses off the range owner before anything is written.
  if [[ "$(reg "$1" "SELECT count(*) FROM slots WHERE slot_id = '$anchor'$(reg_owned "$1" slots);")" != 1 ]]; then
    echo "refused: slot not owned here"; return 0
  fi
  reg "$1" "UPDATE vendors SET api_key_hash = 'hash-at-$1' WHERE prefix = '$anchor';" > /dev/null
  reg "$1" "UPDATE slots SET cert_minted_at = $(now_s), collected_at = $(now_s)
            WHERE slot_id = '$anchor' AND assigned_to IS NOT NULL AND identity_id = '$IDENTITY';" > /dev/null
  echo collected
}
write_a() { collect a > "$SCRATCH/a"; }
write_b() { collect b > "$SCRATCH/b"; }

check() {
  local s
  expect_eq "a: collection while cut off" "$(cat "$SCRATCH/a")" collected
  expect_eq "b: collection while cut off" "$(sed -E 's/^refused.*/refused/' "$SCRATCH/b")" refused
  for s in a b; do
    expect_eq "$s: the org's key hash" \
      "$(reg "$s" "SELECT v.api_key_hash FROM vendors v JOIN slots s ON s.slot_id = v.prefix WHERE s.identity_id = '$IDENTITY';")" hash-at-a
  done
}
