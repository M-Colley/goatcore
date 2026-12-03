# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row P11. Rule X5: a revoke that acts only on what this site can list.
# Pass beyond the common conditions (inventory §10, "B's key and peer cut
# after heal"): a machine with an unused setup key and a peer; while cut off,
# A revokes the machine and B mints a new key and enrols a peer for the same
# machine handle; after heal no setup key and no peer of that machine is left
# at either site.
#
# Driven by: SQL in NetBird's store shape for the netbirdkeys client's
# CutMachine (ops/goat-zenoh-portal/internal/netbirdkeys/netbirdkeys.go), the
# cut behind DELETE /api/machines/{anchor}: delete each unused key named for
# the machine and each peer it owns, as listed at A. B's key and peer are
# nb_mint_key and nb_peer. Once NetBird's ledger takes the design's kind
# netbird.subject, A's cut also writes its ledger row, and the cut is re-run
# where it arrives.

M="hm$(xid | cut -c1-8)"
EXPECT=""

seed() {
  nb_mint_key a "$(xid)" "$M"
  nb_peer a "$(xid)" "$M"
}
write_a() {
  # NetBird's ledger is built (ADR 1193); the kind netbird.subject is not, and
  # its check constraint refuses the kind until it is.
  if [[ "$(nb a "SELECT count(*) FROM pg_constraint WHERE conname = 'goat_revocations_kind_check'
                  AND pg_get_constraintdef(oid) LIKE '%netbird.subject%';")" == 1 ]]; then
    nb a "SELECT goat_revoke('netbird.subject', '$M', 'site_a');" > /dev/null
  fi
  nb a "DELETE FROM setup_keys WHERE name = '$M' AND used_times = 0;"
  nb a "DELETE FROM peers WHERE name = '$M' OR name LIKE '$M-%';"
}
write_b() {
  nb_mint_key b "$(xid)" "$M"
  nb_peer b "$(xid)" "$M-b"
}

check() {
  local s
  for s in a b; do
    expect_eq "$s: setup keys of $M" "$(nb "$s" "SELECT count(*) FROM setup_keys WHERE name = '$M';")" 0
    expect_eq "$s: peers of $M" "$(nb "$s" "SELECT count(*) FROM peers WHERE name = '$M' OR name LIKE '$M-%';")" 0
  done
}
