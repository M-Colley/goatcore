# shellcheck shell=bash disable=SC2034  # sourced by ../run.sh, which reads EXPECT
# Row N19 (inventory rule X15). A NetBird change that Spock applies at a site
# notifies that site's management on channel goat_netbird_applied with the
# row's account id, so management can push its peers a fresh network map
# (island-mode-multi-writer.md §3.4). A site's own write notifies nothing:
# management pushes its own changes itself.
#
# Driven by: SQL. Each site registers a peer (AddPeer) while cut off; a psql
# session at B listens from before B's write until after the heal.

PA=$(xid); PB=$(xid)
EXPECT=""

listen_start() { # listen_start <site>: LISTEN until $SCRATCH/stop exists; output in $SCRATCH/listen.out
  : > "$SCRATCH/listen.out"
  { echo "LISTEN goat_netbird_applied;"
    while [[ ! -e "$SCRATCH/stop" ]]; do echo "SELECT pg_sleep(1);"; sleep 1; done
  } | docker exec -i "$PFX-$1" psql -U postgres -d netbird -X -q -t > "$SCRATCH/listen.out" 2>&1 &
  echo $! > "$SCRATCH/listen.pid"
  sleep 2
}
heard() { grep -c "notification \"goat_netbird_applied\" with payload \"$ACCT\"" "$SCRATCH/listen.out" || true; }

write_a() { nb_peer a "$PA" harness-notify-a; }
write_b() {
  listen_start b
  nb_peer b "$PB" harness-notify-b
  sleep 3
  heard > "$SCRATCH/heard-own"
}

# With HARNESS_FAULT=kill at B, B's database is killed and started again
# before the heal, and the LISTEN session above ends with it: listen again on
# the restarted database, before the heal applies A's peer.
after_kill() { if [[ "$1" == b ]]; then listen_start b; fi; }

check() {
  expect_eq "b: its own write notifies nothing" "$(cat "$SCRATCH/heard-own")" 0
  local n=0
  for _ in $(seq 1 30); do n=$(heard); [[ "$n" -gt 0 ]] && break; sleep 1; done
  touch "$SCRATCH/stop"; wait "$(cat "$SCRATCH/listen.pid")" 2>/dev/null || true
  expect_eq "b: the peer applied from a notifies b's management with its account" "$([[ "$n" -gt 0 ]] && echo yes || echo no)" yes
  expect_eq "b: the peer from a is there" "$(nb b "SELECT count(*) FROM peers WHERE id = '$PA';")" 1
  # A NetBird writer that is not a superuser (DML on the schema) still writes: the trigger reads
  # only a setting any role may read. Rolled back, role and all.
  expect_eq "b: a non-superuser NetBird writer writes" "$(nb b "BEGIN;
    CREATE ROLE harness_nb_writer;
    GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO harness_nb_writer;
    SET LOCAL ROLE harness_nb_writer;
    UPDATE peers SET name = name WHERE id = '$PB';
    SELECT 'wrote';
    ROLLBACK;" 2>&1)" wrote
}
