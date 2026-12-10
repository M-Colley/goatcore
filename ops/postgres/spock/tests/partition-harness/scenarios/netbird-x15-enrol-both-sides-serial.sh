# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row N19. Rule X15: a counter on a shared row. accounts.network_serial is
# bumped by every enrolment and every group, policy, nameserver and peer
# change; setup_keys.used_times by every enrolment. Both sites increment from
# the same value and last-write-wins keeps one, so the serial can go backwards
# for the peers of the other site, and a one-off key can enrol a peer at each.
#
# Driven by: NetBird peers (netbird-client.sh) running `netbird up
# --setup-key` against each site's own management: AddPeer
# (server/peer.go) inserts the peer, adds it to All, increments the key's
# used_times and the account's network_serial, and pushes the account's new
# map to that site's connected peers. Before the cut a home peer enrols at
# each site and holds its Sync stream; a one-off key (usage_limit 1) is
# minted at A.
#   A, cut off: peer pa1 enrols with the one-off key (serial N+1), then pa2
#     with a reusable key (N+2). A's peers hold N+2.
#   B, cut off, a second later: peer pb1 enrols with the same one-off key
#     (N+1). B's row is the later write, so last-write-wins keeps B's N+1,
#     below what A served.
#   The hub (A), after heal: a netbird_push directive, which each site's
#     directives timer carries out once through its own management's API,
#     so management pushes maps holding what arrived by replication.
# Pass beyond the common conditions (inventory §10 "Every peer receives a
# network map after heal"; rule X15):
#   - once replication has caught up after heal, and before the push,
#     network_serial is the same at both sites, not below what either site
#     served, and at or above the highest either site served (SQL). This is
#     what the store's floor and raise triggers (network-serial/netbird.sql)
#     do; the push's own policy changes bump the serial at both sites, so
#     a reading after it would pass without them;
#   - after the push the same holds again (the push only raises it);
#   - every peer holds a map whose serial is at least the highest served, and
#     that map holds every other peer, the other site's included (client);
#   - the key enrolled above its usage_limit is listed in the NetBird store's
#     value_collisions view, the resolution queue's input (SQL).

K="harness-x15-key-$RUN"; KEY=""; KEY_A=""; PUSH=""
PEERS="home-a-$RUN home-b-$RUN pa1-$RUN pa2-$RUN pb1-$RUN"
SERVED_A=""; SERVED_B=""; HEALED_A=""; HEALED_B=""
EXPECT="
b netbird resolution accounts update_update:keep_local 2
b netbird resolution setup_keys update_update:keep_local 1
"

serial() { nb "$1" "SELECT network_serial FROM accounts WHERE id = '$ACCT';"; }
mint_one_off() { # mint_one_off <site> <id>  -> the key; a one-off key as management stores it (nbc_key's shape)
  local k
  k="$(openssl rand -hex 16 | tr '[:lower:]' '[:upper:]')"
  nb "$1" "INSERT INTO setup_keys (id, account_id, key, key_secret, name, type, created_at, expires_at, updated_at,
                                   revoked, used_times, auto_groups, usage_limit, ephemeral, allow_extra_dns_labels)
           VALUES ('$2', '$ACCT', encode(sha256(convert_to('$k', 'UTF8')), 'base64'), '${k:0:5}****', '$2',
                   'one-off', now(), now() + interval '1 day', now(), false, 0, '[]', 1, false, false);" >/dev/null
  echo "$k"
}

seed() {
  nbc_up a b
  local home
  home=$(nbc_key a "harness-x15-home-$RUN")
  sync_all  # the key reaches B before B's home peer uses it
  nbc_enrol a "home-a-$RUN" "$home"
  nbc_enrol b "home-b-$RUN" "$home"
  KEY=$(mint_one_off a "$K")
  KEY_A=$(nbc_key a "harness-x15-a-$RUN")
}
write_a() {
  nbc_enrol a "pa1-$RUN" "$KEY"
  nbc_enrol a "pa2-$RUN" "$KEY_A"
  SERVED_A=$(serial a)
}
write_b() {
  sleep 1
  nbc_enrol b "pb1-$RUN" "$KEY"
  SERVED_B=$(serial b)
}

after_heal() {
  # Replication has caught up (run.sh: ts_wait_replicating, sync_all): what
  # each site holds now comes from the store alone, before the push writes.
  HEALED_A=$(serial a)
  HEALED_B=$(serial b)
  PUSH=$(directive a netbird_push "$ACCT")
}

check() {
  local top=$(( SERVED_A > SERVED_B ? SERVED_A : SERVED_B )) s got served p
  local others=$(( $(wc -w <<<"$PEERS") - 1 ))
  expect_eq "A served above B while cut off" "$(( SERVED_A > SERVED_B ))" 1
  for s in a b; do
    got=$HEALED_A; [[ "$s" == b ]] && got=$HEALED_B
    served=$SERVED_A; [[ "$s" == b ]] && served=$SERVED_B
    expect_eq "$s: before the push, network_serial at or above the highest either site served ($top)" \
      "$(( got >= top ))" 1
    expect_eq "$s: before the push, network_serial not below what $s served ($served)" "$(( got >= served ))" 1
  done
  expect_eq "before the push, network_serial the same at both sites" "$HEALED_A" "$HEALED_B"
  for s in a b; do
    expect_eq "$s: netbird_push carried out" "$(verdict "$s" "$PUSH" | cut -d' ' -f1)" applied
    got=$(serial "$s")
    served=$SERVED_A; [[ "$s" == b ]] && served=$SERVED_B
    expect_eq "$s: network_serial at or above the highest either site served ($top)" "$(( got >= top ))" 1
    expect_eq "$s: network_serial not below what $s served ($served)" "$(( got >= served ))" 1
    if [[ -z "$(nb "$s" "SELECT to_regclass('public.value_collisions');")" ]]; then
      fail "$s: the NetBird store has no value_collisions view"
    else
      expect_eq "$s: key enrolled above its usage_limit in value_collisions" \
        "$(nb "$s" "SELECT count(*) FROM value_collisions WHERE table_name = 'setup_keys' AND value = '$K';")" 1
    fi
  done
  expect_eq "network_serial the same at both sites" "$(serial a)" "$(serial b)"
  for p in $PEERS; do
    nbc_wait_serial "$p" "$top" 30 || true
    expect_eq "$p: holds a map at or above the highest served ($top)" "$(( $(nbc_serial "$p") >= top ))" 1
    expect_eq "$p: its map holds every other peer" "$(nbc_peers "$p")" "$others"
  done
}
