# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row P7. Class 2: changes to an owned record.
# Pass beyond the common conditions (inventory §10, "One collection; the second
# site refuses"): a person onboarded at A asks for their fabric credential at
# both sites while cut off; A hands it out, B refuses, and after heal the slot
# shows one collection, A's, at both sites, and the org opens with A's key only.
#
# Driven by: SQL in the shape of collectFabricCredential
# (ops/goat-zenoh-portal/internal/api/collect.go) at schema version 5 and
# later: it refuses a slot whose round is already collected (slots_effective)
# or already minted, then refuses at a site whose range does not hold the slot
# (RequireSlotOwner, portal_require_slot_owner), then mints the org's key
# (UpdateVendorAPIKey, portal_rotate_api_key), stamps the cert
# (StampSlotCertAt) and records the collection (StampSlotCollectedAt,
# portal_collect_slot). Before the cut the hub (A) declares the ranges, A
# claims slot idx 0 in its own range, stamps the person's identity on it and
# registers its org row, as onboarding does.

SYS="hp$(xid | cut -c1-8)"
IDENTITY="$(python3 -c 'import uuid; print(uuid.uuid4())')"
EXPECT=""

seed() {
  reg_sites
  reg_hub_pool 2
  reg_ranges a:0-0 b:1-1
  reg_claim_idx a "$SYS" > "$SCRATCH/claim"
  ANCHOR="$(reg_slot_at a 0)"
  reg a "UPDATE slots SET identity_id = '$IDENTITY' WHERE slot_id = '$ANCHOR';"
  reg_org a "$ANCHOR"
}
collect() { # collect <site>  -> "collected", or "refused: <reason>"
  local anchor state gen out
  anchor="$(reg "$1" "SELECT slot_id FROM slots WHERE identity_id = '$IDENTITY' AND revoked_at IS NULL;")"
  state="$(reg "$1" "SELECT (collected_at IS NOT NULL)::text || (cert_minted_at IS NOT NULL)::text
                     FROM slots_effective WHERE slot_id = '$anchor';")"
  case "$state" in
    true*) echo "refused: already_collected"; return 0 ;;
    falsetrue) echo "refused: already_minted"; return 0 ;;
  esac
  out="$(reg_do "$1" owner "SELECT portal_require_slot_owner('$anchor');")"
  if [[ "$out" != owner ]]; then echo "$out"; return 0; fi
  gen="$(reg "$1" "SELECT generation FROM slots WHERE slot_id = '$anchor';")"
  reg_do "$1" collected "SELECT portal_rotate_api_key('$anchor', '', 'sha-at-$1');
                         UPDATE slots SET cert_minted_at = $(now_s)
                          WHERE slot_id = '$anchor' AND generation = $gen AND assigned_to IS NOT NULL
                            AND lower(identity_id) IS NOT DISTINCT FROM lower('$IDENTITY');
                         SELECT portal_collect_slot('$anchor', $gen, '$IDENTITY');"
}
write_a() { collect a > "$SCRATCH/a"; }
write_b() { collect b > "$SCRATCH/b"; }

check() {
  local s
  expect_eq "a: A claimed idx" "$(cat "$SCRATCH/claim")" 0
  expect_eq "a: collection while cut off" "$(cat "$SCRATCH/a")" collected
  expect_eq "b: collection while cut off" "$(sed -E 's/^refused.*/refused/' "$SCRATCH/b")" refused
  for s in a b; do
    expect_eq "$s: collections of the slot" \
      "$(reg "$s" "SELECT count(*) || ' ' || string_agg(c.site, ',') FROM slot_collections c JOIN slots s ON s.slot_id = c.slot_id
                   WHERE s.identity_id = '$IDENTITY';")" "1 site_a"
    expect_eq "$s: orgs A's key opens" "$(reg "$s" "SELECT count(*) FROM portal_vendor_ids_for_digest('sha-at-a');")" 1
    expect_eq "$s: orgs B's key opens" "$(reg "$s" "SELECT count(*) FROM portal_vendor_ids_for_digest('sha-at-b');")" 0
  done
}
