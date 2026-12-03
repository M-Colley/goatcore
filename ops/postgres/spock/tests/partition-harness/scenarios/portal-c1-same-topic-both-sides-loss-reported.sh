# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row P19. Class 1, the loss a heal can hide.
# Pass beyond the common conditions: where last-write-wins replaced a row on
# heal, drift-watch reports a loss for that table at each site, although the
# two sites hold the same rows and its compare reports them equal.
#
# Driven by: SQL. Each site registers the same topic of one org while cut off
# (CreateTopic, ops/goat-zenoh-portal/internal/registry/registry.go), A with
# format json and B with format protobuf. From schema version 5 a topic's id is
# derived from its org and key pattern, so both rows take one id; on heal one
# replaces the other at both sites and Spock logs it in spock.resolutions
# (insert_exists, with the two rows' content different). B writes last, so
# B's row is the one kept.

V="h$(xid | cut -c1-9)"
EXPECT="a portal_registry resolution topics insert_exists:apply_remote 1
b portal_registry resolution topics insert_exists:keep_local 1"

seed()    { reg_org a "$V"; }
write_a() { reg_topic a "$V" "$V/sys/same/v1" json > "$SCRATCH/a"; }
write_b() { reg_topic b "$V" "$V/sys/same/v1" protobuf > "$SCRATCH/b"; }

check() {
  echo "    a got id $(cat "$SCRATCH/a"), b got id $(cat "$SCRATCH/b")"
  for s in a b; do
    echo "    $s holds: $(reg "$s" "SELECT string_agg(id || '=' || key_pattern || ':' || format, ' ' ORDER BY id) FROM topics WHERE vendor_prefix='$V';")"
  done
  local s n
  for s in a b; do
    n=$(drift_lost "site_$s" portal_registry topics)
    if [[ "$n" -ge 1 ]]; then ok "$s: drift-watch reports $n topics row(s) replaced on heal"
    else fail "$s: drift-watch reports no topics row replaced on heal (got '$n'), but one topic was lost"; fi
  done
}
