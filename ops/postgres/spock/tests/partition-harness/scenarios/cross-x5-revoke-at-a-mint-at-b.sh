# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row N5. Rule X5: a revoke that acts only on what this site can list,
# recorded against the subject (ledger kind netbird.subject).
# Pass beyond the common conditions (inventory §10, "B's key and peer cut
# after heal"): an operator with a setup key and a peer; while cut off, A
# offboards the operator and B mints a new key and enrols a peer for the same
# operator; after heal no usable key and no peer of the operator is left at
# either site, and an org-mate's key and peer are untouched.
#
# Driven by: SQL in NetBird's store shape for `goat admin onboard <h> --revoke
# --native` (admin.rs revoke_one): delete each peer and revoke each key whose
# name belongs to the operator (peer-<handle>-<org tag>-<goatnet>, the
# peer-name grammar's belongs_to), as listed at A, and record the subject with
# goat_revoke_netbird_subject. B's key and peer are nb_mint_key and nb_peer,
# as an onboard and the client's enrolment write them.

H="h$(xid | cut -c1-8)"
STEM="peer-$H-acme-zagros"
MATE="peer-${H}x-acme-zagros"
EXPECT=""

seed() {
  nb_mint_key a "$(xid)" "$STEM-2026-12-01"
  nb_peer a "$(xid)" "$STEM-2026-12-01-laptop"
  nb_mint_key a "$(xid)" "$MATE-2026-12-01"
  nb_peer a "$(xid)" "$MATE-2026-12-01-laptop"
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
  nb_mint_key b "$(xid)" "$STEM-2026-12-02"
  nb_peer b "$(xid)" "$STEM-2026-12-02-phone"
}

check() {
  local s
  for s in a b; do
    expect_eq "$s: usable keys of $STEM" "$(nb "$s" "SELECT count(*) FROM setup_keys WHERE name LIKE '$STEM-%' AND NOT revoked;")" 0
    expect_eq "$s: peers of $STEM" "$(nb "$s" "SELECT count(*) FROM peers WHERE name LIKE '$STEM-%';")" 0
    expect_eq "$s: the org-mate's usable keys" "$(nb "$s" "SELECT count(*) FROM setup_keys WHERE name LIKE '$MATE-%' AND NOT revoked;")" 1
    expect_eq "$s: the org-mate's peers" "$(nb "$s" "SELECT count(*) FROM peers WHERE name LIKE '$MATE-%';")" 1
    expect_eq "$s: subject revocations in the ledger" \
      "$(nb "$s" "SELECT count(*) FROM goat_revocations WHERE kind = 'netbird.subject' AND subject_id = '$STEM';")" 1
  done
}
