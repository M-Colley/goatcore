# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row N19, class 1. ADR 1237: the extract chooses a site's mesh peers by the
# site each enrolled at, which NetBird's peers row does not record.
# goat_peer_provenance (network-serial/netbird.sql) holds it: an origin-only
# trigger on peers writes the enrolling site's Spock node name, and the row
# replicates in netbird_mgmt (docs/design/phoenix-provenance.md §3).
#
# Driven by: NetBird peers (netbird-client.sh) running `netbird up
# --setup-key` against each site's own management, as the X15 scenario does.
#   Before the cut a home peer enrols at A.
#   A, cut off: peer pa enrols.
#   B, cut off: peer pb enrols.
# Pass beyond the common conditions: after heal each of the three peers has
# one goat_peer_provenance row at both sites, naming the site it enrolled at
# (site_a, site_a, site_b), and no peer has a row naming another site.
# Expected resolutions: the two cut-off enrolments each bump the shared
# accounts.network_serial and the key's setup_keys.used_times from the same
# value, and B keeps its own (rule X15, netbird-x15-enrol-both-sides-serial).
# goat_peer_provenance itself resolves nothing: each row has its own key.

K="harness-prov-key-$RUN"; KEY=""
PEERS="home-a-$RUN pa-$RUN pb-$RUN"
EXPECT="
b netbird resolution accounts update_update:keep_local 1
b netbird resolution setup_keys update_update:keep_local 1
"

seed() {
  nbc_up a b
  KEY=$(nbc_key a "$K")
  sync_all  # the key reaches B before B's peer uses it
  nbc_enrol a "home-a-$RUN" "$KEY"
}
write_a() { nbc_enrol a "pa-$RUN" "$KEY"; }
write_b() { nbc_enrol b "pb-$RUN" "$KEY"; }

site_of() { # site_of <site> <peer name>: the enrolling site its row names at <site>, else none
  nb "$1" "SELECT coalesce(string_agg(g.created_site, ',' ORDER BY g.created_site), 'none')
             FROM peers p JOIN goat_peer_provenance g ON g.peer_id = p.id
            WHERE p.name = '$2';"
}

check() {
  local s p want
  for s in a b; do
    for p in $PEERS; do
      want=site_a; [[ "$p" == "pb-$RUN" ]] && want=site_b
      expect_eq "$s: $p enrolled at $want" "$(site_of "$s" "$p")" "$want"
    done
    expect_eq "$s: a row for every peer of the scenario" \
      "$(nb "$s" "SELECT count(*) FROM peers p WHERE p.name LIKE '%-$RUN'
                    AND NOT EXISTS (SELECT 1 FROM goat_peer_provenance g WHERE g.peer_id = p.id);")" 0
  done
}
