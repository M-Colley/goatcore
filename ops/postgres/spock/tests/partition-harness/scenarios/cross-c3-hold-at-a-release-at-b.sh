# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Rows N12, N13 (and C17, the console's release request that runs N13).
# Rule X6 for the hold, X14 for the release: a hold is ledger kind
# netbird.hold, one row per group the peer is held out of; a release names
# the hold events it ends.
# Pass beyond the common conditions (inventory §10, "release names the hold;
# result does not depend on site clocks"): P1 is held before the cut. While
# cut off, A releases P1 and holds it again, and B, a second later by its
# clock, releases the hold it saw and puts P1 back in its group; A holds P2,
# which B still holds in the group. After heal P1 and P2 are out of the role
# group and in the probation group at both sites, and one hold stands for
# each.
#
# Driven by: SQL in NetBird's store shape for lifecycle-sweep.py. Quarantine
# lane (N12): `PUT /api/groups/{id}` into <SITE>-PROBATION-<role> and out of
# the role group, then goat_netbird_hold. Release lane (N13):
# goat_netbird_hold_release, then `PUT /api/groups/{id}` back into the groups
# it returns and out of the probation group.

R=$(xid); PROB=$(xid); P1=$(xid); P2=$(xid)
# Both sites bump the network serial (B's, a second later, is kept); both
# releases delete P1's probation row and put P1 back in the role group. A's
# three bumps reach B after B's one: the first two are kept local at B; A's
# served serial then raises B's (inventory X15) inside Spock's apply, so B's
# row was last written by A and A's third bump applies without a conflict.
EXPECT="
b netbird resolution accounts update_update:keep_local 2
b netbird resolution group_peers delete_delete:skip 1
b netbird resolution group_peers insert_exists:keep_local 1
"

quarantine() { # quarantine <site> <peer>
  nb "$1" "BEGIN;
           INSERT INTO group_peers (account_id, group_id, peer_id) VALUES ('$ACCT', '$PROB', '$2') ON CONFLICT DO NOTHING;
           DELETE FROM group_peers WHERE group_id = '$R' AND peer_id = '$2';
           UPDATE accounts SET network_serial = network_serial + 1 WHERE id = '$ACCT';
           COMMIT;"
  nb "$1" "SELECT goat_netbird_hold('$2', ARRAY['$R'], '$PROB', '$1-sweep');" > /dev/null
}
release() { # release <site> <peer>
  local groups
  groups=$(nb "$1" "SELECT array_to_string(goat_netbird_hold_release('$2', '$1-console'), ',');")
  [[ "$groups" == "$R" ]] || fail "$1: release of $2 returned '$groups', want the role group"
  nb "$1" "BEGIN;
           INSERT INTO group_peers (account_id, group_id, peer_id) VALUES ('$ACCT', '$R', '$2') ON CONFLICT DO NOTHING;
           DELETE FROM group_peers WHERE group_id = '$PROB' AND peer_id = '$2';
           UPDATE accounts SET network_serial = network_serial + 1 WHERE id = '$ACCT';
           COMMIT;"
}

seed() {
  nb_peer a "$P1" "harness-hold-p1-$RUN"; nb_peer a "$P2" "harness-hold-p2-$RUN"
  nb a "INSERT INTO groups (id, account_id, name, issued, resources) VALUES
          ('$R', '$ACCT', 'HARNESS-ROLE-$RUN', 'api', '[]'), ('$PROB', '$ACCT', 'HARNESS-PROBATION-ROLE-$RUN', 'api', '[]');
        INSERT INTO group_peers (account_id, group_id, peer_id) VALUES ('$ACCT', '$R', '$P1'), ('$ACCT', '$R', '$P2');"
  quarantine a "$P1"
}
write_a() {
  release a "$P1"
  quarantine a "$P1"
  quarantine a "$P2"
}
write_b() {
  sleep 1
  release b "$P1"
}

inn() { nb "$1" "SELECT count(*) FROM group_peers WHERE group_id='$2' AND peer_id='$3';"; }
check() {
  local s
  for s in a b; do
    expect_eq "$s: P1 out of the role group"   "$(inn "$s" "$R" "$P1")" 0
    expect_eq "$s: P1 in the probation group"  "$(inn "$s" "$PROB" "$P1")" 1
    expect_eq "$s: P2 out of the role group"   "$(inn "$s" "$R" "$P2")" 0
    expect_eq "$s: P2 in the probation group"  "$(inn "$s" "$PROB" "$P2")" 1
    expect_eq "$s: holds standing for P1" "$(nb "$s" "SELECT array_to_string(goat_netbird_holds('$P1'), ',');")" "$R"
    expect_eq "$s: holds standing for P2" "$(nb "$s" "SELECT array_to_string(goat_netbird_holds('$P2'), ',');")" "$R"
  done
}
