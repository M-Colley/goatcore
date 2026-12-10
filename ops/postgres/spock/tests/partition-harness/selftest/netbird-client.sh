# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Self-test of the harness's NetBird client (netbird-client.sh), not an
# inventory §10 scenario: run it as `run.sh selftest/netbird-client.sh`.
#
# A peer enrolled at A before the cut holds a network map. A second peer
# enrols at A's management while A is cut off (or inside the delay); A's
# management pushes the account's next map, and the first peer accepts it:
# its serial rises and it sees the second peer. Management runs at both
# sites, so the one at B is shown to come up against B's database too.

EXPECT=""

seed() {
  nbc_up a b
  K=$(nbc_key a selftest-nbc)
  nbc_enrol a nbc-one "$K"
  nbc_wait_serial nbc-one 1
  S0=$(nbc_serial nbc-one)
  P0=$(nbc_peers nbc-one)
}
write_a() {
  nbc_enrol a nbc-two "$K"
  nbc_wait_serial nbc-one $((S0 + 1)) || true
}

check() {
  expect_eq "nbc-one held a map before the second peer enrolled" "$(( S0 >= 1 ))" 1
  expect_eq "nbc-one saw no other peer before the second enrolled" "$P0" 0
  expect_eq "nbc-one accepted a later map after nbc-two enrolled" "$(( $(nbc_serial nbc-one) > S0 ))" 1
  expect_eq "nbc-one's map holds nbc-two" "$(nbc_peers nbc-one)" 1
  expect_eq "nbc-two's map holds nbc-one" "$(nbc_peers nbc-two)" 1
  expect_eq "nbc-one ignored no map" "$(nbc_ignored nbc-one)" 0
  for s in a b; do
    expect_eq "$s: management at site $s running" "$(docker inspect -f '{{.State.Running}}' "$PFX-nbm-$s")" true
  done
}
