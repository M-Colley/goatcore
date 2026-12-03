# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row N2. Class 1 (a reissue is a new key row) meeting rule X5: an offboard
# at A while B reissues the operator's key, the design's §6 case "a revoke at
# A while B reissues the key" (ledger kind netbird.subject).
# Pass beyond the common conditions: after heal the old key is revoked and the
# key B issued is not usable at either site, and the operator has no peer.
#
# Driven by: SQL in NetBird's store shape. A: the offboard (admin.rs
# revoke_one) deletes the operator's peers and revokes the keys it lists, and
# records the subject with goat_revoke_netbird_subject. B, cut off: the
# reissue (admin.rs reissue_handset_key_native, run by the onboard-runner from
# the console): `PUT /api/setup-keys/{id}` revoked on the old key, then
# `POST /api/setup-keys` for a new key under the operator's name.

H="h$(xid | cut -c1-8)"
STEM="peer-$H-zagros"
K_OLD=$(xid); K_NEW=$(xid)
# Both sites revoke the old key; B keeps its own copy of that update.
EXPECT="
b netbird resolution setup_keys update_update:keep_local 1
"

seed() {
  nb_mint_key a "$K_OLD" "$STEM-2026-12-01"
  nb_peer a "$(xid)" "$STEM-2026-12-01-handset"
}
write_a() {
  nb a "BEGIN;
        DELETE FROM group_peers WHERE peer_id IN (SELECT id FROM peers WHERE name LIKE '$STEM-%');
        DELETE FROM peers WHERE name LIKE '$STEM-%';
        UPDATE setup_keys SET revoked = true, updated_at = now() WHERE name LIKE '$STEM-%' AND NOT revoked;
        UPDATE accounts SET network_serial = network_serial + 1 WHERE id = '$ACCT';
        COMMIT;"
  nb a "SELECT goat_revoke_netbird_subject('$STEM', 'site_a-operator');" > /dev/null
}
write_b() {
  nb b "UPDATE setup_keys SET revoked = true, updated_at = now() WHERE id = '$K_OLD';"
  nb_mint_key b "$K_NEW" "$STEM-2026-12-02"
}

check() {
  local s
  for s in a b; do
    expect_eq "$s: old key revoked" "$(nb "$s" "SELECT coalesce((SELECT revoked::text FROM setup_keys WHERE id='$K_OLD'),'<absent>');")" true
    expect_eq "$s: reissued key revoked" "$(nb "$s" "SELECT coalesce((SELECT revoked::text FROM setup_keys WHERE id='$K_NEW'),'<absent>');")" true
    expect_eq "$s: peers of $STEM" "$(nb "$s" "SELECT count(*) FROM peers WHERE name LIKE '$STEM-%';")" 0
  done
}
