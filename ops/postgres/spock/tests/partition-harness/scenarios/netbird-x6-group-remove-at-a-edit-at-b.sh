# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Rows N10, N11. Rule X6: a peer removed from a group is a revocation
# (class 3): ledger kind netbird.group_peer, captured from the removal, with a
# guard that refuses re-adding the pair without a reinstate (an extension of
# ADR 1193).
#
# Driven by: SQL, in the shape of NetBird's UpdateGroup (server/group.go):
# AddPeerToGroup / RemovePeerFromGroup on group_peers for the difference, then
# a save of the whole groups row, then a network_serial bump.
#   A, cut off: `goat admin platform-admin revoke` on an ungoverned scope
#     (platform_admin.rs apply_mesh, N10): `PUT /api/groups/{id}` without P1.
#   B, cut off, a second later: `goat members move --apply` (members.rs
#     run_move, N11): `PUT /api/groups/{id}` from B's plan, which still lists
#     P1 and moves P3 in. B holds the pair (G, P1) already, so its
#     AddPeerToGroup for P1 is ON CONFLICT DO NOTHING and writes nothing;
#     B's writes are the insert of (G, P3), the whole groups row and the
#     serial.
# Pass beyond the common conditions: P1 out of the group at both sites after
# heal; P2 and P3 in it.

G=$(xid); P1=$(xid); P2=$(xid); P3=$(xid)
EXPECT="
b netbird resolution groups update_update:keep_local 1
b netbird resolution accounts update_update:keep_local 1
"

save_group() { # save_group <site>   UpdateGroup's whole-row save and the serial bump
  nb "$1" "UPDATE groups SET name = name, issued = issued, resources = resources WHERE id = '$G';
           UPDATE accounts SET network_serial = network_serial + 1 WHERE id = '$ACCT';"
}
seed() {
  nb_peer a "$P1" "harness-x6-p1-$RUN"; nb_peer a "$P2" "harness-x6-p2-$RUN"; nb_peer a "$P3" "harness-x6-p3-$RUN"
  nb a "INSERT INTO groups (id, account_id, name, issued, resources) VALUES ('$G', '$ACCT', 'HARNESS-X6-$RUN', 'api', '[]');
        INSERT INTO group_peers (account_id, group_id, peer_id) VALUES ('$ACCT', '$G', '$P1'), ('$ACCT', '$G', '$P2');"
}
write_a() {
  nb a "DELETE FROM group_peers WHERE group_id = '$G' AND peer_id = '$P1';"
  save_group a
}
write_b() {
  sleep 1
  nb b "INSERT INTO group_peers (account_id, group_id, peer_id) VALUES ('$ACCT', '$G', '$P1'), ('$ACCT', '$G', '$P2'), ('$ACCT', '$G', '$P3')
          ON CONFLICT (group_id, peer_id) DO NOTHING;"
  save_group b
}

inn() { nb "$1" "SELECT count(*) FROM group_peers WHERE group_id='$G' AND peer_id='$2';"; }
check() {
  for s in a b; do
    expect_eq "$s: P1 stays out of the group" "$(inn "$s" "$P1")" 0
    expect_eq "$s: P2 in the group"           "$(inn "$s" "$P2")" 1
    expect_eq "$s: P3 moved in at B"          "$(inn "$s" "$P3")" 1
  done
}
