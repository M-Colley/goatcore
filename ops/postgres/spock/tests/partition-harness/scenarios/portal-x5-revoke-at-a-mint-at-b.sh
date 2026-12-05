# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row P11. Rule X5: a revoke that acts only on what this site can list.
# Pass beyond the common conditions (inventory §10, "B's key and peer cut
# after heal"): a machine with an unused setup key and a peer; while cut off,
# A revokes the machine and B mints a new key and enrols a peer for the same
# machine; after heal no usable key and no peer of that machine is left at
# either site, another machine whose handle begins with this one's and '-'
# keeps its key and peer and can mint and enrol again, and a new key for the
# machine is refused at both sites.
#
# Driven by: SQL in NetBird's store shape for the portal's machine revoke,
# DELETE /api/machines/{anchor} (ops/goat-zenoh-portal/internal/api/
# machine_revoke.go): CutMachine (internal/netbirdkeys/netbirdkeys.go)
# deletes the unused key named machine-<handle> and each peer the machine
# owns (named <handle>, machine-<handle> or machine-<handle>-<host>, less the
# names a longer machine's key covers), as listed at A; then the portal records the machine's subject with
# goat_revoke_netbird_machine(handle, actor) in NetBird's store. B's key and
# peer are nb_mint_key and nb_peer, named as the portal's mint and the
# NetBird management image name them.

H="hm$(xid | cut -c1-8)"
KEY="machine-$H"
MATE="$H-1"             # a different machine whose handle begins with H-
EXPECT=""

seed() {
  nb_mint_key a "$(xid)" "$KEY"
  nb_peer a "$(xid)" "$KEY-host"
  nb_mint_key a "$(xid)" "machine-$MATE"
  nb_peer a "$(xid)" "machine-$MATE-host"
}
write_a() {
  nb a "BEGIN;
        DELETE FROM setup_keys WHERE name = '$KEY' AND used_times = 0;
        DELETE FROM peers WHERE (name IN ('$H', '$KEY') OR name LIKE '$KEY-%')
                            AND name <> 'machine-$MATE' AND name NOT LIKE 'machine-$MATE-%';
        COMMIT;"
  nb a "SELECT goat_revoke_netbird_machine('$H', 'site_a-portal');" > /dev/null
}
write_b() {
  nb_mint_key b "$(xid)" "$KEY"
  nb_peer b "$(xid)" "$KEY-laptop"
  nb_peer b "$(xid)" "$H"
}

check() {
  local s
  for s in a b; do
    expect_eq "$s: usable keys of $H" \
      "$(nb "$s" "SELECT count(*) FROM setup_keys WHERE name = '$KEY' AND NOT revoked;")" 0
    expect_eq "$s: peers of $H" \
      "$(nb "$s" "SELECT count(*) FROM peers WHERE (name IN ('$H', '$KEY') OR name LIKE '$KEY-%')
                    AND name <> 'machine-$MATE' AND name NOT LIKE 'machine-$MATE-%';")" 0
    expect_eq "$s: $MATE's usable keys" \
      "$(nb "$s" "SELECT count(*) FROM setup_keys WHERE name = 'machine-$MATE' AND NOT revoked;")" 1
    expect_eq "$s: $MATE's peers" \
      "$(nb "$s" "SELECT count(*) FROM peers WHERE name = 'machine-$MATE-host';")" 1
    expect_eq "$s: the portal's mint refusal for $H" \
      "$(nb "$s" "SELECT goat_netbird_machine_revoked('$H');")" t
    if nb_mint_key "$s" "$(xid)" "$KEY" > /dev/null 2>&1; then
      fail "$s: a new key for $H was stored after heal"
    else
      ok "$s: a new key for $H is refused after heal"
    fi
  done
  for s in a b; do
    if nb_mint_key "$s" "$(xid)" "machine-$MATE" > /dev/null 2>&1 \
       && nb_peer "$s" "$(xid)" "machine-$MATE-$s" > /dev/null 2>&1; then
      ok "$s: $MATE mints a new key and enrols a peer after heal"
    else
      fail "$s: $MATE's new key or peer was refused after heal"
    fi
  done
}
